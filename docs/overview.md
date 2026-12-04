# Airport Parcel Scout

Local tool for computing driving isochrones and querying vector parcels that intersect their boundaries. Every extraction is traced by airport, time, source and date.

Project documentation and research notes are also kept in the Obsidian vault, under `Proyectos/airport-parcel-scout/`.

## What it includes

- Catalog of operational airports and five project sites, differentiated by status and geographic confidence. The coordinates in `airports.json` are airport reference markers; they are not used on their own as a car routing origin.
- World map with search by country/code/name and filters by status.
- Configurable driving isochrones; initial values: 15, 30, 45 and 60 minutes.
- Read-only extraction via 40 adapters configured in 30 countries: 38 active pilots, one candidate source and one LINZ source that requires an API key. There are 106 operational airports and five airport sites in planning/construction; the coverage report indicates which isochrones and extractions are ready, in progress or pending. No connector implies universal national coverage unless expressly stated. King County prohibits selling its data without written permission. Status, scope, licence and limits: [market factsheet](docs/additional-open-parcel-markets.md), [recent research](docs/additional-source-findings-2026-10-05.md) and [adapters](data/parcel-source-adapters.json).
- Spatial querying is done with the linear geometry of each isochrone. An interior parcel that neither crosses nor touches the line is neither downloaded nor shown as a match.
- Adjustable spatial tolerance (10 m by default, 0–100 m). `0 m` uses exact `intersects`; with tolerance, ArcGIS queries parcels at that distance from the line.
- Local SQLite database with an R-tree index, extraction log, parcel polygons deduplicated by source/UPI and relations with airport, threshold and isochrone geometry.
- The dashboard loads saved results when the airport is selected. The extraction runs when the isochrones are computed; it does not require importing files. Manual GeoJSON is still available as an auxiliary option.
- CSV export of the visible table.
- Source discovery: a global OpenAddresses scan records links to `parcels` layers; a separate scan checks the countries of our airports.
- Audit of portals and parcel data leads in 20 countries in [parcel-source-country-audit.json](data/parcel-source-country-audit.json); verified and pending connectors are in [parcel-source-adapters.json](data/parcel-source-adapters.json).
- Technical review of the proposed cadastral URLs, with real endpoints, layers, limits and query results: [endpoint validation](docs/provided-endpoint-validation-2026-10-05.md).
- Car routing origins are managed separately from the ARP markers. When an origin exists, a terminal or parking access way is chosen and checked against Valhalla `auto`; projects may use low-confidence proxies, identified as such. The points and their limits are in [airport-routing-origins.json](data/airport-routing-origins.json), [airport-routing-origin-validation.json](data/airport-routing-origin-validation.json) and [the origin review](docs/airport-routing-origin-review.md).
- Access requirements for markets without active extraction: [country access audit](docs/country-access-requirements-2026-10.md). The recent expansion adds Madrid, Warsaw, Ljubljana, five Croatian airports, Brussels and five Norwegian airports; the European, Asian and regional candidates are described in [source and limits research](docs/source-expansion-2026-10-05.md).
- Pipeline design in [parcel-data-pipeline.md](docs/parcel-data-pipeline.md).

## Starting on Windows

The launcher uses `http://127.0.0.1:8768` by default to avoid confusion with other local copies. It can be changed with `$env:AIRPORT_PARCEL_PORT=8770` before running `./start.ps1`.

1. Install Python 3.10 or later if it is not installed.
2. Run `start.ps1` from File Explorer or from PowerShell.
3. `http://127.0.0.1:8768` will open by default.

The isochrone server used by default is the public Valhalla demonstration instance hosted by FOSSGIS. It is suitable for manual testing, has no SLA and is subject to reasonable use. For fully local execution, install Valhalla and set `VALHALLA_BASE_URL=http://localhost:8002` before running `start.ps1`.

The base map uses public OpenStreetMap tiles over the internet. Parcels are queried explicitly when computing the isochrones of the selected airport. Only IDs and polygons that cross the lines are requested; the full interior of the access areas is not queried.

The origin of each isochrone must be located on an access way to the terminal or to a nearby parking lot and checked against the Valhalla `auto` network. The center/ARP only represents the airport on the map. Projects under construction may use provisional proxies that are clearly identified. Revalidate the points after editing `airport-routing-origins.json`.

When changing an origin, run `python tools/validate_routing_origins.py --write`, then the `--direct` extraction indicated below and finally `python tools/audit_parcel_store.py`. The last step saves an integrity report, current relations, GeoJSON structure and counts per airport.

## Automatic extraction and local database

The pipeline supports ArcGIS FeatureServer/MapServer adapters, OGC WFS 2.0 with GeoJSON and GML 3.2, GeoJSON ZIP and shapefile ZIP. Rwanda uses the Kigali and Bugesera layers from [LAIS](https://geodata.rw/server/rest/services/LAISData/Bugesera_Parcels/FeatureServer/0); Panama uses the sweep FeatureServer of [ANATI](https://sigigntg.anati.gob.pa/arcgisserver/rest/services/Hosted/BARRIDOSV2/FeatureServer/0); Moldova uses `cadastru_data:terenuri` from [geodata.gov.md](https://geodata.gov.md/geoserver/cadastru_data/wfs); Argentina uses `idera:Parcela` from [GeoARBA](https://geo.arba.gov.ar/geoserver/idera/wfs), which covers only Buenos Aires; Greece covers Attica and Central Macedonia. Cyprus adds the official INSPIRE vector service of the [DLS](https://eservices.dls.moi.gov.cy/inspire/rest/services/INSPIRE/CP_CadastralParcels/MapServer/1), with a CC BY 4.0 licence, for LCA and PFO. The coverage of each layer is documented separately and a regional service is never assumed to be equivalent to a complete national cadastre. Each connector checks the schema, validates pages and geometries, transforms to EPSG:4326 and uses an allowlist of attributes that omits owners.

When an airport is selected and 15/30/45/60 minutes are computed, the server queries each line and saves only those polygons. ArcGIS first retrieves the matching IDs; WFS pages the candidate geometries and filters locally against the actual line. WFS GML without a reported total is read by following the `next` link, with candidate limits and entity verification; queries with a maximum area are subdivided to respect the provider's limit. The segments overlap and are deduplicated by source ID. The default tolerance is 10 m. The database `data/airport-parcels.sqlite3` stores geometry, allowed attributes, source ID, query date, geometry version and `parcel × airport × threshold` relations. SQLite maintains an R-tree to load only polygons of the visible area.

The coverage changes with each extraction. Generate the [current report per airport](docs/airport-data-coverage.md) with `py -3 tools/report_airport_coverage.py`; then run `py -3 tools/audit_parcel_store.py` to validate geometries, current relations and the R-tree index. The counts describe only the published layers and the parcels that touch each edge, not complete national cadastres.

To automatically resume all configured pending extractions, including saving isochrones when there is no parcel source:

```powershell
py -3 -u tools/extract_all_accessible.py --include-no-source --pause-seconds 5
```

The process works airport by airport, skips current results, retries transient failures, splits ArcGIS/WFS batches when the server limits the response and continues with the next airport if a source does not respond. Each completed extraction is saved; if an update fails, the last complete result is kept. The SQLite database is local and is excluded from Git.

If the driving route is available but the parcel provider fails, save the isochrones for that airport separately. The operation does not declare parcels as downloaded and can be repeated later with the normal extraction:

```powershell
py -3 -u tools/extract_all_accessible.py --airport HKG --airport OSL --isochrones-only
```

```powershell
python tools/extract_parcel_pilot.py --minutes 15 30 45 60 --tolerance-m 10
```

To call the pipeline directly and write to the same SQLite database (for example, when testing a WFS):

```powershell
python tools/extract_parcel_pilot.py --airport RMO --minutes 15 30 45 60 --tolerance-m 10 --direct
```

To repeat the Auckland and Christchurch extraction with LINZ, run `tools/run_nz_with_linz_key.ps1` from a PowerShell console. The script prompts for the key with hidden input, keeps it only in the environment of that process during execution and deletes it when finished. Do not pass credentials as arguments, nor save them in files or in SQLite.

The Rwanda, Panama, Moldova and Argentina extractions are local technical tests. We found no explicit commercial licence for these layers. Keep the attribution and do not redistribute or sell geometries until you obtain written confirmation from each authority. The area calculated from geometry is a cartographic estimate, not legal area.

## Parcel source inventory

With an internet connection, run the scan limited to the 20 airport markets:

```powershell
python tools/discover_openaddresses_parcels.py
```

To traverse the entire OpenAddresses repository, use:

```powershell
python tools/discover_openaddresses_parcels_global.py
```

The global inventory is stored in `data/openaddresses-global-parcel-sources.json`; the one for the 20 markets, in `data/openaddresses-parcel-sources.json`. Both keep the definitions that label a layer as `parcels`, with download/service links, scope, format and licence when those metadata are published. Neither downloads the parcels. A definition is a lead: the official link, geometry, coverage, date and terms of use must be tested. OpenAddresses does not relicense the original data; each source keeps its own terms.

Global OpenAddresses sweep: 2,892 definitions in 71 country codes, with 1,394 entries declaring `parcels` layers in 17 codes; these are references that require validation, not a guaranteed national coverage. OpenAddresses also publishes address sources, but it does not guarantee an address for every parcel nor does it standardize the providers' licence. Address-to-parcel association must be treated as separate enrichment via a spatial join and must preserve source, date and precision. Address points, cadastral polygons and portal references must not be confused.

OSINT-for-countries helps find records and portals, but it does not replace validation with the authority. For Europe, [Open Cadastral Map](https://www.mapsforeurope.org/datasets/cadastral-all) is a WMS/WMTS view and a provider directory: it does not offer cadastral download from that service. For vector data you must contact the national provider. LINZ receives `LINZ_API_KEY` only in the process environment and it is never saved in the configuration or in SQLite. Open Maps for Europe tokens are also not versioned; its Cadastral Address, Building and Parcel services available for this account are WMS/WMTS.

## Sources and limits

- Operational points: OurAirports. They are airport reference points, not necessarily the vehicle access to the terminal. Accuracy varies and the source link is kept in each record.
- Bishoftu: approximate center of the area described in the African Development Bank ESIA; do not use as an exact road entrance.
- Bugesera: approximate site point; the project entity confirms that it is under construction.
- Bulakan: approximate center of the project, based on its environmental assessment; its large area means the point is not the gate of a future terminal.
- Long Thanh: ARP coordinate from the Country B AIP. The operating status must be reconciled with current operational notices before an investment analysis.
- The isochrone covers the road graph available in Valhalla/OSM. The engine simplifies the edge to 5 m for this comparison. An estimated isochrone is not equivalent to a rush-hour traffic prediction.
- There is no homogeneous public cadastral layer for all countries. A country without a connector or an empty query does not mean that no parcels exist; it may indicate a lack of coverage, permission, geometry or service response.
- The polygons are geospatial evidence from the source and may have partial coverage. The calculated areas do not certify legal boundaries, ownership, availability, buildability or investment suitability.
- The connectors are read-only and have attribute allowlists; they do not request personal data of owners. The program does not bypass authentication or access controls. Sources with a token or agreement remain disabled.

## Useful repositories and sources

- Valhalla (open routing and isochrone engine): <https://github.com/valhalla/valhalla>
- Openrouteservice (self-hostable alternative): <https://github.com/GIScience/openrouteservice>
- OpenAddresses (catalog of sources and layers, irregular parcel coverage): <https://github.com/openaddresses/openaddresses>
- OSINT directory by country (useful for discovering portals; not a source of truth): <https://github.com/OSINT-for-countries>
- Open Cadastral Map / Open Maps for Europe (pan-European view with links to national providers): <https://eurogeographics.org/news/ome2-adds-five-new-countries-to-final-release-of-open-cadastral-map/>
- OurAirports (airport reference data): <https://ourairports.com/data/>

## Structure

```text
airport-parcel-scout/
  data/airports.json       operational points and sources
  data/projects.json       new or under-development airports
  data/parcel-sources.json directories for discovering cadastral sources
  data/parcel-source-adapters.json active and candidate connectors
  data/parcel-source-country-audit.json audit of 20 countries
  data/airport-parcels.sqlite3 local database generated by the extractions
  data/airport-routing-origins.json catalog of chosen access points and references
  parcel_pipeline.py       ArcGIS queries, normalization and SQLite/R-tree
  tools/discover_openaddresses_parcels.py optional OpenAddresses inventory
  tools/extract_parcel_pilot.py reproducible Kigali and Bugesera extraction
  tools/validate_routing_origins.py access check in Valhalla auto
  tools/audit_parcel_store.py     SQLite integrity and quality audit
  server.py                local server and Valhalla proxy
  start.ps1                Windows launcher
  index.html               interface
  app.js                   map, isochrones and parcel import
  styles.css               styles
```

## Repository and local data

The private repository is alvarovaqueroserantes/airport-parcel-scout. The working copy on this machine is at `<home>\Documents\GitHub\airport-parcel-scout`.

Git versions the code, the catalogs and the documentation. The database `data/airport-parcels.sqlite3` contains parcel geometries from sources with different licences and redistribution conditions; it also occupies around 2.05 GB. For this reason, the database and its SQLite WAL/SHM files are excluded from Git via `.gitignore` and remain on this machine. A new clone does not include the existing extractions: it requires restoring an authorized local copy or running the permitted connectors again.

Do not save LINZ keys, EuroGeographics tokens or other credentials in the repository. Use environment variables or the local credential store. To preserve the state of the database, stop the server and the extraction processes before copying `data/airport-parcels.sqlite3`; keep the backup copies together and do not upload the database to GitHub.
