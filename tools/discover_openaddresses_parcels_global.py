#!/usr/bin/env python3
"""Inventory parcel-layer source definitions across OpenAddresses.

This reads source metadata only. It does not download parcel datasets or
interpret the upstream license as permission to reuse those datasets.
"""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen
import json
import sys


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "openaddresses-global-parcel-sources.json"
API = "https://api.github.com/repos/openaddresses/openaddresses"
RAW = "https://raw.githubusercontent.com/openaddresses/openaddresses"
MAX_WORKERS = 8


def fetch_json(url):
    """Fetch JSON with a small retry budget for transient GitHub failures."""
    request = Request(url, headers={"User-Agent": "AirportParcelScout/0.1 source-catalog"})
    for attempt in range(4):
        try:
            with urlopen(request, timeout=35) as response:
                return json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            if exc.code not in (429, 500, 502, 503, 504) or attempt == 3:
                raise
        except (URLError, TimeoutError, json.JSONDecodeError, UnicodeDecodeError):
            if attempt == 3:
                raise
        sleep(0.75 * (2**attempt))


def source_paths(branch):
    metadata = fetch_json(API)
    branch = metadata.get("default_branch", branch)
    encoded_branch = quote(branch, safe="")
    tree = fetch_json(f"{API}/git/trees/{encoded_branch}?recursive=1")
    if tree.get("truncated"):
        raise RuntimeError("GitHub returned a partial tree; refusing to save an incomplete inventory.")
    paths = []
    for item in tree.get("tree", []):
        path = item.get("path", "")
        parts = path.split("/")
        if len(parts) >= 3 and parts[0] == "sources" and path.endswith(".json"):
            paths.append(path)
    return branch, tree.get("sha"), paths


def read_source(branch, path):
    try:
        source = fetch_json(f"{RAW}/{quote(branch, safe='')}/{quote(path, safe='/')}")
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        return [], {"source_file": path, "error": str(exc)}

    layers = source.get("layers", {})
    parcel_layers = layers.get("parcels", []) if isinstance(layers, dict) else []
    if isinstance(parcel_layers, dict):
        parcel_layers = [parcel_layers]

    parts = path.split("/")
    country_code = parts[1] if len(parts) > 1 else None
    records = []
    for layer in parcel_layers if isinstance(parcel_layers, list) else []:
        if not isinstance(layer, dict):
            continue
        conform = layer.get("conform")
        records.append(
            {
                "country_code": country_code,
                "coverage": source.get("coverage", {}),
                "source_file": path,
                "layer_name": layer.get("name"),
                "website": layer.get("website"),
                "data": layer.get("data"),
                "protocol": layer.get("protocol"),
                "format": conform.get("format") if isinstance(conform, dict) else None,
                "license": layer.get("license"),
                "skipped": layer.get("skip", False),
                "source_definition": f"{RAW}/{quote(branch, safe='')}/{quote(path, safe='/')}",
            }
        )
    return records, None


def main():
    try:
        branch, tree_sha, paths = source_paths("master")
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
            results = list(pool.map(lambda path: read_source(branch, path), paths))
    except (HTTPError, URLError, TimeoutError, RuntimeError, KeyError, json.JSONDecodeError) as exc:
        print(f"Could not query OpenAddresses catalog: {exc}", file=sys.stderr)
        return 1

    sources = []
    errors = []
    for records, error in results:
        sources.extend(records)
        if error:
            errors.append(error)
    sources.sort(
        key=lambda item: (
            str(item.get("country_code", "")),
            str(item.get("coverage", {}).get("state", "")),
            str(item.get("coverage", {}).get("city", "")),
            str(item.get("layer_name", "")),
        )
    )
    definitions_by_country = Counter(path.split("/")[1] for path in paths)
    parcels_by_country = Counter(source["country_code"] for source in sources)
    payload = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "repository": "https://github.com/openaddresses/openaddresses",
        "branch": branch,
        "tree_sha": tree_sha,
        "source_definitions_scanned": len(paths),
        "countries_with_source_definitions": len(definitions_by_country),
        "source_definitions_by_country_code": dict(sorted(definitions_by_country.items())),
        "parcel_layers_found": len(sources),
        "parcel_layers_by_country_code": dict(sorted(parcels_by_country.items())),
        "source_read_errors": errors,
        "note": (
            "Metadata discovery only. A listed source may be stale, partial, skipped, "
            "non-cadastral, or subject to upstream terms. Verify the government source, "
            "geometry, geographic coverage, freshness, and license before ingesting."
        ),
        "sources": sources,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Branch: {branch} (tree {tree_sha})")
    print(f"Source definitions reviewed: {len(paths)} in {len(definitions_by_country)} country codes")
    print(f"Parcel layers found: {len(sources)} in {len(parcels_by_country)} country codes")
    print(f"Source read errors: {len(errors)}")
    print(f"Inventory: {OUT}")
    if errors:
        print("Some definitions could not be read; see source_read_errors in the JSON.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
