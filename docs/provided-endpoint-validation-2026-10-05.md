# Verification of proposed cadastral endpoints

**Check:** 5 October 2026. The shared links were compared against the official services, `GetCapabilities`/metadata and the available local extraction tests. A root domain or a viewer is not a parcel query URL.

## Europe

| Market | Proposed URL | Verified data service | Practical result |
|---|---|---|---|
| Spain | `https://meh.es` | INSPIRE WFS of Catastro, `CP:CadastralParcel`; ATOM feed per municipality | The real WFS query in EPSG:25830 returned GML 3.2 with 9/9 entities in a 100 × 100 m BBOX. The Madrid connector obtains counts by BBOX, limits queries to 4,500 features and subdivides spatially; it does not depend on `startIndex`. The adapter is active for MAD; the run and its four thresholds appear in the local coverage report. The DGC coverage excludes the Basque Country and Navarre and the service requires accepting the access/use licence. |
| Italy | `https://agenziaentrate.gov.it` | [INSPIRE WFS of Agenzia delle Entrate](https://wfs.cartografia.agenziaentrate.gov.it/inspire/wfs/owfs01.php), type `CP:CadastralParcel` | `GetCapabilities` responded 200 and declares the layer. The tested output is GML; the tested CQL line filter returned `InvalidFormat`. A parcel query by isochrone has not yet been completed. |
| Poland | `https://geoportal.gov.pl` | [Aggregated EGiB WFS of GUGiK](https://mapy.geoportal.gov.pl/wss/service/PZGIK/EGIB/WFS/UslugaZbiorcza), type `ms:dzialki` | `GetCapabilities` responded 200. Geoportal describes an aggregation of 385 county WFS services and the official [GUGiK client for QGIS](https://github.com/GlownyUrzadGeodezjiIKartografii/pobierz_dane_GUGiK) confirms `ms:dzialki`. The active adapter uses GML 3.2 pages, `next` tracking, reprojection from EPSG:2180 and spatial filtering; it only includes the coverage actually published by each county. |
| France | `https://geopf.fr` | [Géoplateforme WFS](https://data.geopf.fr/wfs/ows), type `CADASTRALPARCELS.PARCELLAIRE_EXPRESS:parcelle` | The proposed domain is not the endpoint. The correct WFS already feeds the local extractions; vector coverage and results per airport are in [the market record](additional-open-parcel-markets.md). |
| Netherlands | `https://nationaalgeoregister.nl` | [Agency P Kadastrale Kaart V5 WFS](https://service.agencyp.nl/agencyr/kadastralekaart/wfs/v5_0), type `kadastralekaart:Perceel` | The registry portal is not the WFS. `GetCapabilities` responded 200; the CQL filter is ignored, but FES XML `DWithin` works. The AMS update attempt timed out; the previous complete extraction is kept and it needs to be retried when the provider responds. |
| Belgium | `https://minfin.fgov.be` | [INSPIRE service of FPS Finance](https://ccff02.minfin.fgov.be/geoservices/arcgis/rest/services/INSPIRE/CP/MapServer/exts/InspireFeatureDownload/service) | The agency root is not a vector request. The FES `DWithin` filter failed; a `hits` test with BBOX returned six candidates, but an airport query omitted `numberMatched`. The adapter follows GML `next` and filters locally. If the server cuts a full page without a `next` link, it subdivides the BBOX and queries again; it only publishes the run when all fragments end with a short page without `next`. |
| Norway | [Kartverket / Geonorge](https://wfs.geonorge.no/skwms1/wfs.matrikkelen-eiendomskart-teig?service=WFS&request=GetCapabilities) | WFS 2.0 `app:Teig`, GML, native EPSG:25833, WGS84 output | The INSPIRE WFS that failed with 502 was replaced. The new official WFS responded anonymously to capabilities, schema, count and GML page; `uuidTeig` is the ID and `teigareal` the area. `outputFormat` is omitted and the GML YX order is normalized. Five airports are configured for re-extraction. `data.norge.no` publishes CC BY 4.0 licence. |
| Luxembourg | `https://geoportail.lu` | [INSPIRE WFS of ACT](https://wms.inspire.geoportail.lu/geoserver/ows), type `cp:CP.CadastralParcel` | The geoportal is the discovery entry point, not the query endpoint. The anonymous WFS with GeoJSON and pagination works; LUX is already extracted. |

## South America

| Market | Proposed URL | Verified data service | Practical result |
|---|---|---|---|
| Córdoba, Argentina | `https://mapascordoba.gob.ar` | [IDECOR WFS](https://idecor-ws.mapascordoba.gob.ar/geoserver/idecor/parcelas/wfs), layer `idecor:parcelas` | The geoportal root is not the WFS. The segmented, paginated and locally filtered query finished for COR: 15.202 unique polygons at four isochrone boundaries. IDECOR also publishes a parcel API by polygon that asks for a key; this POC uses the public WFS and does not store that key. |
| Buenos Aires, Argentina | `https://arba.gov.ar` | [GeoARBA WFS](https://geo.arba.gov.ar/geoserver/idera/wfs), layer `idera:Parcela` | The agency root is not the endpoint. EZE has a local extraction from the province of Buenos Aires, 39.452 unique polygons. It does not represent the Argentine national cadastre; commercial reuse remains unclear. |
| Bogotá, Colombia | `https://catastrobogota.gov.co` | [ArcGIS REST Lote, layer 0](https://serviciosgis.catastrobogota.gov.co/arcgis/rest/services/catastro/lote/MapServer/0) | Official metadata describes lots and accepts GeoJSON; anonymous spatial queries around Bogotá timed out both in previous tests and in the check of 5 October. No geometry was incorporated. |
| Medellín, Colombia | `https://medellin.gov.co` | [ArcGIS REST of urban properties, layer 6](https://portalidem.metropol.gov.co/server/rest/services/DISTRITO_MEDELLIN_CATASTRO/MapServer/6) | The real endpoint is metropolitan/municipal. EOH has 4.530 unique polygons; the coverage area does not extend to the MDE airport in Rionegro. The reuse licence does not appear in the metadata. |
| Uruguay | `https://mef.gub.uy` | [ArcGIS REST SNIG/DNC, layer 1](https://web.snig.gub.uy/arcgisserver/rest/services/Uruguay/SNIG_Catastro/MapServer/1) | The ministry portal is not the endpoint. MVD has 10.168 unique polygons. The layer declares national rural and urban cadastral coverage, but the applicability of the licence to the live service requires confirmation. |
| Santiago, Chile | `https://minvu.cl` | [FeatureServer of Santiago properties](https://services9.arcgis.com/kKJR3Qt68ohAWuet/ArcGIS/rest/services/Predios_Santiago/FeatureServer/0/query) | The table attributes a WFS layer to MINVU, but the vector layer found is a derived/mirror ArcGIS service, not that WFS. It is marked CC BY-NC 4.0; it is not enabled for a commercial product. |

## United States

`https://arcgis.com` does not identify a county service. REST services must point to a specific instance, service, layer and `query` operation.

| Market | Verified data service | Practical result |
|---|---|---|
| Los Angeles County, California | [Assessor Parcel FeatureServer, layer 0](https://cache.gis.lacounty.gov/cache/rest/services/LACounty_Cache/LACounty_Parcel/FeatureServer/0) | Polygon query and pagination work. LAX, BUR and LGB are extracted. The redistribution licence was not identified; local use with attribution. |
| Miami-Dade, Florida | [MD Land Information MapServer, parcel layer](https://gisweb.miamidade.gov/arcgis/rest/services/MD_LandInformation/MapServer/26) | MIA and OPF are extracted. No explicit licence was identified in the service; keep locally until reuse is clarified. |
| Travis County, Texas | [TCAD public MapServer, layer 0](https://gis.traviscountytx.gov/server1/rest/services/Boundaries_and_Jurisdictions/TCAD_public/MapServer/0) | Metadata available, but the geometric query around AUS timed out; there is no validated extraction. |
| King County, Washington | [Parcel Area FeatureServer, layer 0](https://services.arcgis.com/Ej0PsM5Aw677QF1W/arcgis/rest/services/PARCEL_AREA_439/FeatureServer/0) | Polygon query, pagination and linear intersection tested. No validated origin has yet been associated with the SEA airport. The layer warns of generalized geometry, aggregated condominium parcels and approximations; it is not equivalent to a legal boundary. |
| Cook County, Illinois | [Parcel FeatureServer, layer 0](https://gis.cookcountyil.gov/hosting/rest/services/Hosted/Parcel/FeatureServer/0) | The query did not respond in the test. The conditions found restrict network redistribution without permission; it is not enabled. |

## Integration rule

To mark a source as operational we require an exact endpoint and layer, metadata, format/CRS, a real spatial filter, pagination, retrieved polygon geometry, permitted fields, airport coverage and a documented licence. A portal URL, an image WMS or an empty/timeout result does not satisfy those tests. Local queries record only polygons that touch the isochrone line with the run's tolerance; they do not mean that the whole region has complete coverage.

## Why generic templates are not enough

The examples `&bbox=...` and `count=500&startIndex=...` cannot be pasted uniformly onto a root domain. Each WFS needs the service URL, the real layer name, version and CRS; the axis order may vary and many services respond GML even when JSON is requested. `count` and `startIndex` correspond to WFS 2.0 pagination; WFS 1.x services may use other parameters or may not allow pagination. `GetCapabilities` must be inspected and the first page validated before starting an extraction.

In ArcGIS REST, `where=1=1` should not be used for this need either: it requests all rows of the layer. The correct query is against the specific layer, spatially restricting each segment of the isochrone line and using the format and pagination that server admits. Then IDs are deduplicated and the geometric intersection is confirmed locally, because a BBOX only produces candidates and can also return false positives. This is how candidates around the isochrone are downloaded, not entire cadastres.

## Suggested priority for adapting the new sources

1. **Spain:** implement the ATOM index per municipality and local filtering first; it avoids starting with the tiled GML WFS, although it requires selecting municipalities that cover the isochrones and accepting the licence. The Madrid feed and index were inspected live, but the cadastral packages were not downloaded nor were parcels added to SQLite.
2. **Poland:** adapt the national WFS `ms:dzialki`; the authority confirms that it aggregates 385 county WFS, but the coverage reflects what those local services actually publish.
3. **Italy:** implement GML parsing and validate the service's spatial filter before enabling it.
4. **Bogotá and county ArcGIS sources:** prioritize query by geometry and retrieval by IDs; until a complete query by isochrone finishes, keep them as candidates without publishing partials.
