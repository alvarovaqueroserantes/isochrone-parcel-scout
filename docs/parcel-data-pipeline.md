# Access to parcels by country and intersection with contours

## The result we want to produce

The unit of the result is a **parcel–airport–threshold** relationship. A parcel is included only when its polygon touches or crosses the line of an isochrone. Being inside the isochrone is not enough.

| Minimum field | Use |
|---|---|
| `airport_id` | Airport or project site that originates the isochrone |
| `parcel_source_id` | Official parcel identifier, if it exists |
| `contour_minutes` | Threshold whose line touches the parcel: 15, 30, 45… |
| `geometry` | Original or normalized parcel polygon |
| `area_ha` | Area derived from the geometry if the source does not provide it |
| `source_id`, `source_url` | Portal, layer and source URL |
| `retrieved_at`, `source_updated_at` | Extraction date and available update date |
| `license`, `crs`, `source_precision` | Traceability, permitted use and spatial quality |

A parcel can touch several lines, so it generates several relationships with the same `parcel_source_id`. In the visual table one row per parcel can be kept and its thresholds gathered into a single column.

## How to locate each country's source

A separate source record is kept per country and, when the authorities change, even per region. OSINT for Countries and OpenAddresses serve to discover candidates. The cadastral authority, the national geoportal or the regional government are the ones that determine the source and its conditions.

For each candidate the following is documented:

- Owning authority, layer name and administrative scope.
- What the geometry represents: legal parcel, fiscal unit, certified holding, planning lot or an approximation.
- Service or format: OGC API Features, WFS, ArcGIS FeatureServer, GeoPackage, Shapefile, GeoJSON or other.
- Stable parcel key, available fields and coordinate system.
- Licence, mandatory attribution, access requirements, maximum size, pagination and update frequency.
- Actual coverage of the airport surroundings and known limits.

A layer must not be assumed cadastral just because it has polygons or is titled “parcel”. Nor is an empty result interpreted as an absence of parcels: it may indicate that the source does not cover that region.

## Efficient download

The query is restricted to each boundary line, not to the fill of the isochrone or its bounding box. When the service allows a spatial relationship, the line is sent to the server and it returns only parcels that intersect it. A metric tolerance is applied as distance to the line when the service supports it. If a source only offers BBOX, candidates are retrieved by pages and the exact intersection is done locally; a WMS layer is not considered parcel geometry.

- **OGC API Features**: inspect `/collections`, choose the parcel collection and request `/collections/{id}/items?bbox=…`; respect the `next` links and the published CRS.
- **ArcGIS FeatureServer**: query `/FeatureServer/{layer}/query`, request IDs via `returnIdsOnly` with the line as `esriGeometryPolyline` and `spatialRel=esriSpatialRelIntersects`; retrieve geometry in small batches with only permitted fields and explicit CRS. For tolerance, use `distance`/`units` only if the layer declares that it supports it.
- **WFS**: use `GetCapabilities` to find layers and CRS; `GetFeature` with a spatial filter to obtain polygons. Some portals publish only WMS: that serves to view maps, but does not deliver the individual polygons that the table needs.
- **GIS package**: save original and metadata; convert with GDAL/QGIS to GeoPackage or GeoJSON and transform to WGS 84 to interoperate with the isochrones.

The official documentation of [OGC API Features](https://ogcapi.ogc.org/features/overview.html) describes paginated querying by collection and box (`bbox`). The [`query` operation of ArcGIS Feature Service](https://developers.arcgis.com/rest/services-reference/enterprise/query-feature-service-layer/) accepts geometries as filters and spatial relationships, including `intersects`.

## Correct geometric intersection

1. Valhalla returns a reach polygon for each threshold.
2. The boundary ring of the polygon is extracted as a line. The filled polygon is not used to select parcels.
3. `parcel.geometry intersects isochrone.boundary` is tested. The line can touch a boundary edge or cross the parcel polygon.
4. An optional tolerance in metres is offered for precision errors between networks and cadastres. The tolerance is applied as a narrow band around the line and is saved in the calculation's metadata. `0 m` means exact geometric intersection.
5. The ID, area, representative coordinate, thresholds touched and source lineage are returned. Invalid geometries or doubtful IDs are kept in an error log, instead of being counted silently.

The 15, 30, 45 and 60-minute lines are independent thresholds. A large parcel may touch more than one. The areas are estimates from a road network and a calculation hour; they do not represent live traffic nor do they certify that a parcel can legally reach the road.

## First available inventory

The OpenAddresses focal scan of 4 October 2026 reviewed 48 definitions in Argentina, Brazil, Kazakhstan, Peru and Saudi Arabia; none declared a `parcels` layer, and another 15 target markets had no definitions there. A later sweep of the global catalogue reviewed 2.892 definitions in 71 country codes and found 1.394 `parcels` entries in 17 codes, with no matches in the 20 airport markets of the POC. These are metadata inventories, not uniform vector files. The focal result is in `data/openaddresses-parcel-sources.json`; the market research is in `data/parcel-source-country-audit.json`.

There are additional candidates that should be treated with their limits: the [SIGEF of INCRA, Brazil](https://www.gov.br/conecta/catalogo/apis/sigef-geo) represents certified or regularizing georeferenced rural parcels, not the whole cadastre; the [IGN geoportal of Peru](https://www.gob.pe/es/9039-acceder-al-geoportal-institucional-del-instituto-geografico-nacional) is a geospatial catalogue that requires identifying parcel layers one by one; and the [Bugesera master GIS, Rwanda](https://geodata.rw/server/rest/services/Overlays/Bugesera_Masterplan/MapServer) contains airport and infrastructure context, not owners or a complete cadastre.

## Local pilot status

The project has read-only adapters for ArcGIS FeatureServer/MapServer, OGC WFS 2.0 and the national GeoJSON download of data.gov.sg. The LAIS layers of Rwanda (KGL and BUG), ANATI of Panama (PTY), Geo Data Moldova (RMO) and GeoARBA Argentina (EZE) return polygons when querying their contours. Moldova uses WFS 2.0 with permitted fields `codcadastral`, `landuse`, `typeproperty` and `aria`, and omits the HTML field `description`; GeoARBA keeps geometry, `cca`, `ara1` and `sag`, excluding `pda`. In Rwanda the source CRS appears as `wkid: 0`; Moldova uses EPSG:4026. The WFS output is requested in EPSG:4326. The licences of the four original sources are not confirmed for commercial use; keep local results with attribution until conditions are agreed with each authority.

### Sources of the added markets

The configuration brings together 27 adapters in 20 countries, including LINZ with a key, NSW/Vicmap in Australia, King County for Seattle, GUGiK for Warsaw and Catastro INSPIRE for Madrid. The extractions keep only parcels that touch the 15, 30, 45 or 60-minute drive lines, with a tolerance of 10 m. See [the current status per airport](airport-data-coverage.md) and the [market record](additional-open-parcel-markets.md).

| Source | Method and configured scope | Status and controls |
|---|---|---|
| Country C, SLA Cadastral Land Parcel | National GeoJSON from [data.gov.sg](https://data.gov.sg/datasets/d_e7395d743076a2bcc487b0d12b9bf33b/view), filtered locally against the SIN contours. | SIN extraction completed. SLA Open Data licence with attribution and declared commercial use. |
| France, Parcellaire Express | WFS 2.0 of Géoplateforme/IGN: `CADASTRALPARCELS.PARCELLAIRE_EXPRESS:parcelle`; NCE was retrieved from the official GeoJSON per department of [Cadastre Etalab](https://cadastre.data.gouv.fr/datasets/cadastre-etalab). | All nine airports have saved results. NCE uses the department 06 file (Alpes-Maritimes), not a complete national coverage; its 60-minute isochrone may fall outside that department. Licence Ouverte according to the record. |
| New Zealand, LINZ Primary Parcels (50772) | National WFS 2.0, with spatial filter. | Requires an API key. It is supplied with a hidden prompt to the `tools/run_nz_with_linz_key.ps1` script, only during the run and without keeping it in SQLite/configuration. The layer is CC BY 4.0; it does not include title/owner geometries. AKL and CHC were refreshed correctly (runs 117 and 118) and both have the four thresholds saved. The current results appear in [additional markets](additional-open-parcel-markets.md). |
| Queensland, QSCF layer 115 | ArcGIS FeatureServer and paginated spatial queries. | All eight airports have saved results. Queensland only, not all of Australia; CC BY 4.0 according to Queensland Open Data. The graphical cadastre does not replace a legal survey. |
| British Columbia, ParcelMap BC layer 218 | ArcGIS MapServer, GeoJSON output and spatial pagination. | All eight airports have saved results. British Columbia only; review stratum classes and licence before interpreting coverage or redistributing. |
| Tasmania, LIST Cadastral Parcels | ArcGIS MapServer layer 0, line queries with tolerance and paginated geometry. | HBA/LST completed; 5.238 and 4.466 unique parcels. Tasmania only; licence linked by metadata CC BY 3.0 Australia. |
| Victoria, Vicmap Parcel | ArcGIS FeatureServer layer 0, spatial IDs and paginated geometry. | Active pilot for MEL and AVV after testing the ID-first queries and batch retrieval. The current report indicates whether the complete extraction finished. |
| New South Wales, NSW Cadastre | ArcGIS MapServer layer 0. | Active pilot for SYD. A test retrieved 11.829 IDs from the 15-minute boundary and verified the geometries by batches; the current report indicates the complete result. |
| Finland, MML INSPIRE | National WFS 2.0, GeoJSON, projected BBOX queries and local filtering. | HEL completed with four thresholds and 17.652 unique parcels. |
| Czechia, ČÚZK INSPIRE | WFS 2.0 in EPSG:5514, native BBOX and reprojection with PyProj. | PRG pilot active; check the current report for the final result. |
| Poland, GUGiK EGiB | Official aggregated WFS `ms:dzialki`, GML 3.2 in EPSG:2180; segmented native BBOX, GML parsing and pagination via `next` link. Only geometry and `ID_DZIALKI` are requested. | Adapter verified and enabled for WAW. The complete 15/30/45/60 run is pending. GUGiK aggregates 385 county WFS; the published coverage may vary. The Geoportal declares geometry and basic attributes free for any use; keep attribution and exclude owner data. |

The airports, provider, permitted fields and registered licence are in [`parcel-source-adapters.json`](../data/parcel-source-adapters.json). The coverage of Queensland and British Columbia is state/provincial, not national; the parcel layers do not certify ownership, availability for purchase, buildability or investment suitability.
The GPU does not accelerate the observed extraction phase: the dominant time is the response of WFS/ArcGIS services and their query limits, not local geometry calculations. The Victoria failures after 17–18 minutes were HTTP 504/400 responses from the remote server.

The tabular snapshot of five pilot queries that follows is historical (before the latest markets and retries). Do not use it to infer the current status; the [current report per airport](airport-data-coverage.md) is generated from the local SQLite and reflects isochrones, last-run status and current counts. The historical numbers reflect only the polygons that touched those boundaries, not national totals:

| Airport | 15 min | 30 min | 45 min | 60 min | Unique parcels | Parcel–threshold relationships |
|---|---:|---:|---:|---:|---:|---:|
| KGL | 1.615 | 4.616 | 4.815 | 3.080 | 13.999 | 14.126 |
| BUG | 408 | 1.503 | 3.972 | 3.178 | 8.927 | 9.061 |
| PTY | 1.896 | 2.813 | 1.171 | 400 | 6.244 | 6.280 |
| RMO | 1.836 | 5.405 | 11.863 | 21.282 | 39.821 | 40.386 |
| EZE | 2.013 | 7.894 | 15.603 | 14.064 | 39.452 | 39.574 |

A parcel that touches two lines counts once in `Unique parcels` and twice in `Parcel–threshold relationships`. The exact survey prior to 0 m appears in the per-country log; that count may vary when the isochrone or the source layer changes.

The initial audit of 5 October is a snapshot previous to the new runs. Re-run `py -3 tools/audit_parcel_store.py` to update [the quality report](../data/parcel-db-quality-report-2026-10-05.json). Temporary failures keep the last complete run; an empty contour does not claim that no parcels exist. R-tree filters geometries for the visible area of the map.

### Road origin, not ARP

The detailed report and its associated JSON describe each origin validated against OSM `auto`; proximity to the graph does not demonstrate the exact access nor that the way is public. The map uses the airport marker and the routing calculation uses the road origin, separate from the ARP. Bulakan (NMIA) uses a low-confidence proxy on a way 2,6 km from the project centre, identified as an estimate and not as real terminal access. See [the origins report](airport-routing-origin-review.md) and [the snap result](../data/airport-routing-origin-validation.json).

When a point changes, re-run `python tools/validate_routing_origins.py` and then `python tools/extract_parcel_pilot.py --airport KGL --airport BUG --airport PTY --airport RMO --airport EZE --minutes 15 30 45 60 --tolerance-m 10 --direct`. The pipeline stores `routing_origin_json` both in `extraction_runs` and in `isochrone_contours`; if an extraction fails, it leaves the previous contours and associations published. A successful execution replaces the hashes and removes relationships that no longer touch the current contours, without deleting geometries that remain linked.

The Moldova and GeoARBA WFS accepted spatial counts and returned paginated geometries; complex lines are split into overlapping segments of up to 150 vertices and transient connection failures are retried. The current runs store 39.821 unique parcels near RMO and 39.452 near EZE, with a tolerance of 10 m. Peru COFOPRI/SERFOR returned zero intersections near LIM; since the layer is partial, that result is marked as unresolved coverage. Sources with a token, account or agreement remain disabled.

## Next steps

1. Review the 20 origins whose fit to the road graph exceeds 10 m and confirm their access to terminal or parking before interpreting the times.
2. Confirm reuse conditions for ANATI, NLA, geodata.gov.md and GeoARBA before exposing results outside this environment; keep attribution and review the ParcelMap BC licence for redistribution.
3. Validate source CRS and area units, and mark derived areas as approximate. An empty result does not mean an absence of parcels.
