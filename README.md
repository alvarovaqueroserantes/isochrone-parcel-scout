# Isochrone Parcel Scout

> Computes driving-time isochrones around points of interest and extracts the land parcels they cross, with full provenance.

![domain](https://img.shields.io/badge/domain-Geospatial-0A66C2)
![status](https://img.shields.io/badge/status-portfolio-555)
![license](https://img.shields.io/badge/license-MIT-blue)

**Domain:** Geospatial · Data pipelines  ·  **Topics:** `geospatial` `isochrones` `cadastre` `data-pipeline` `gis`

---

## 1. Problem

Finding land within X minutes of an airport or hub means stitching routing engines with dozens of national cadastral services, each with its own API and limits.

## 2. Approach

Valhalla driving isochrones per site; their boundary lines query parcel services through a library of country adapters; results are deduplicated into a local SQLite/R-tree store with an extraction log, and shown on a world map dashboard.

## 3. Architecture

```mermaid
flowchart LR
  S[Site catalogue] --> I[Valhalla isochrones 15/30/45/60 min]
  I --> A[Country adapters: ArcGIS / WFS / REST]
  A --> D[(SQLite + R-tree, extraction log)]
  D --> M[Map dashboard + CSV export]
```

## 4. Key capabilities

- ~40 parcel-source adapters across ~30 countries
- Configurable time thresholds and spatial tolerance
- Boundary-intersection queries (interior parcels are not downloaded)
- Source discovery and endpoint validation tooling
- Traceability by site, threshold, source and date

## 5. Tech stack

Python · Valhalla · SQLite R-tree · vanilla JS map UI

## 6. Quickstart

```bash
pip install -r requirements.txt
python server.py      # then open http://127.0.0.1:8768
```

## 7. Project structure

| Path | Purpose |
|---|---|
| `parcel_pipeline.py` | Extraction pipeline |
| `server.py` | Local API + static server |
| `app.js, index.html` | Map dashboard |
| `tools/` | Source discovery and validation |
| `docs/` | Pipeline design and source audits |
| `tests/` | Tests |

## 8. Design decisions

- Query with the isochrone *line*, not the polygon, to bound download volume.
- Every row carries its source and extraction time.

## 9. Status & data policy

Working local tool. Site catalogue and extracted parcels are not included.

This repository is **data-agnostic**: it contains no client data, personal data, credentials or proprietary
datasets. Inputs are supplied by the user at runtime and are never committed.

## 10. Author & license

Built by **[Álvaro Vaquero Serantes](https://github.com/alvarovaqueroserantes)** — physicist turned AI solutions
engineer (AI FDE · AI Engineer · AI Solutions Architect).

License: MIT. See [LICENSE](LICENSE). Detailed legacy documentation: [`docs/overview.md`](docs/overview.md).
