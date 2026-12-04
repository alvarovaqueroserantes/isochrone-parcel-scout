#!/usr/bin/env python3
"""Inventory OpenAddresses source definitions that publish a parcels layer.

This fetches metadata only. It does not download the parcel datasets.
"""

from concurrent.futures import ThreadPoolExecutor
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen
import json
import sys


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "openaddresses-parcel-sources.json"
API = "https://api.github.com/repos/openaddresses/openaddresses"
RAW = "https://raw.githubusercontent.com/openaddresses/openaddresses"
COUNTRIES = {
    "uz": "Uzbekistan", "et": "Ethiopia", "ma": "Morocco", "kz": "Kazakhstan",
    "my": "CountryA", "ge": "Georgia", "al": "Albania", "kh": "CountryG",
    "vn": "CountryB", "in": "India", "sa": "Saudi Arabia", "om": "Oman",
    "th": "CountryE", "ar": "Argentina", "pa": "Panama", "pe": "Peru",
    "md": "Moldova", "rw": "Rwanda", "ph": "CountryF", "br": "Brazil",
}


def fetch_json(url):
    request = Request(url, headers={"User-Agent": "AirportParcelScout/0.1 source-catalog"})
    with urlopen(request, timeout=35) as response:
        return json.loads(response.read().decode("utf-8"))


def source_paths(branch):
    metadata = fetch_json(API)
    branch = metadata.get("default_branch", branch)
    encoded_branch = quote(branch, safe="")
    tree = fetch_json(f"{API}/git/trees/{encoded_branch}?recursive=1")
    if tree.get("truncated"):
        raise RuntimeError("GitHub returned a partial tree; refusing to generate an incomplete inventory.")
    paths = []
    for item in tree.get("tree", []):
        path = item.get("path", "")
        parts = path.split("/")
        if len(parts) >= 3 and parts[0] == "sources" and parts[1] in COUNTRIES and path.endswith(".json"):
            paths.append((path, parts[1]))
    return branch, paths


def read_source(branch, entry):
    path, country_code = entry
    try:
        source = fetch_json(f"{RAW}/{quote(branch, safe='')}/{path}")
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        return [], {"source_file": path, "error": str(exc)}

    coverage = source.get("coverage", {})
    layers = source.get("layers", {})
    parcel_layers = layers.get("parcels", []) if isinstance(layers, dict) else []
    if isinstance(parcel_layers, dict):
        parcel_layers = [parcel_layers]
    records = []
    for layer in parcel_layers if isinstance(parcel_layers, list) else []:
        if not isinstance(layer, dict):
            continue
        records.append({
            "country_code": country_code,
            "country": COUNTRIES[country_code],
            "coverage": coverage,
            "source_file": path,
            "layer_name": layer.get("name"),
            "website": layer.get("website"),
            "data": layer.get("data"),
            "protocol": layer.get("protocol"),
            "format": (layer.get("conform") or {}).get("format") if isinstance(layer.get("conform"), dict) else None,
            "compression": layer.get("compression"),
            "license": layer.get("license"),
            "source_definition": f"{RAW}/{quote(branch, safe='')}/{path}",
        })
    return records, None


def main():
    try:
        branch, paths = source_paths("master")
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda entry: read_source(branch, entry), paths))
    except (HTTPError, URLError, TimeoutError, RuntimeError, KeyError, json.JSONDecodeError) as exc:
        print(f"Could not query the OpenAddresses catalog: {exc}", file=sys.stderr)
        return 1

    sources = []
    errors = []
    for records, error in results:
        sources.extend(records)
        if error:
            errors.append(error)
    sources.sort(key=lambda item: (item["country"], str(item.get("coverage", {}).get("state", "")), str(item.get("coverage", {}).get("city", "")), str(item.get("layer_name", ""))))
    definitions_by_country = Counter(code for _, code in paths)
    payload = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "repository": "https://github.com/openaddresses/openaddresses",
        "branch": branch,
        "candidate_countries": COUNTRIES,
        "source_definitions_scanned": len(paths),
        "source_definitions_by_country": {code: definitions_by_country.get(code, 0) for code in sorted(COUNTRIES)},
        "parcel_layers_found": len(sources),
        "source_read_errors": errors,
        "note": "Metadata candidates only; dataset availability, legal meaning, currency and licensing require per-source review.",
        "sources": sources,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Definitions reviewed: {len(paths)}")
    print(f"Countries with definitions: {len(definitions_by_country)} of {len(COUNTRIES)}")
    print("Definitions by country: " + ", ".join(f"{COUNTRIES[code]}={count}" for code, count in sorted(definitions_by_country.items())))
    print(f"Parcel sources/layers found: {len(sources)}")
    print(f"Inventory: {OUT}")
    if errors:
        print(f"Warning: {len(errors)} definitions could not be read; see source_read_errors in the JSON.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
