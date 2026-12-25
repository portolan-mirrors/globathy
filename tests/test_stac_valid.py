#!/usr/bin/env python3
"""Validate STAC objects and declared extensions with stac-node-validator.

Only STAC documents are passed to the validator, so style JSON is excluded.
Fails when the validator is absent or any document fails validation.

Run: python3 tests/test_stac_valid.py
"""
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from publish import load_config  # noqa: E402

INSTALL = "npm install --global stac-node-validator@2.0.0"
validator = shutil.which("stac-node-validator")
if validator is None:
    raise SystemExit(f"stac-node-validator is not installed; run: {INSTALL}")

config = load_config()
base = ROOT / config["publish_dir"]
paths: list[str] = []
for path in sorted(base.rglob("*.json")):
    rel = path.relative_to(base)
    if any(part.startswith(".") for part in rel.parts):
        continue
    if path.name.endswith(".style.json") or "styles" in rel.parts:
        continue
    try:
        doc = json.loads(path.read_text())
    except json.JSONDecodeError as exc:
        raise SystemExit(f"error  {rel}: invalid JSON ({exc})") from exc
    if isinstance(doc, dict) and doc.get("type") in {"Catalog", "Collection", "Feature"}:
        paths.append(str(path))

if not paths:
    raise SystemExit(f"no STAC objects found in {config['publish_dir']}/")

raise SystemExit(subprocess.run([validator, *paths]).returncode)
