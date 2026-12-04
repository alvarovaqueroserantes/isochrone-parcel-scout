# Country parcel source audit

**Cut-off:** 5 October 2026. **Scope:** the 20 countries of the airports included in the original POC. It is not a worldwide census of cadastres; later additions are documented separately.

The matrix summarises source discovery in the 20 initial markets; the specific requirements for account, API, payment, approval, licence and coverage are in [the 2026-10 access audit](country-access-requirements-2026-10.md). The road accesses of the airports and projects are in [the airport routing origin register](airport-routing-origin-review.md). Since that audit, new markets and tests were added; the detail of the specific services suggested in the last list is in [the extended endpoint validation](provided-endpoint-validation-2026-10-05.md) and in [the additional markets fact sheet](additional-open-parcel-markets.md).

## Executive outcome

There is no single public download that guarantees the complete parcel cadastre of all these countries. Community directories allow discovering leads, but real access and coverage are determined by national or local authorities. The global OpenAddresses sweep reviewed 2.892 definitions in 71 country codes: it identified 1.394 records declaring a `parcels` layer in 17 codes, but none of the 20 target countries declares a parcel layer in the catalogue. These definitions are not 1.394 national cadastres; many are municipal or regional.

The first POC ran extractions in four countries: Rwanda (KGL and BUG), Panama (PTY), Moldova (RMO) and Argentina (EZE, Buenos Aires province). The catalogue was later extended with local connectors for 15 countries, plus LINZ with a key; the recent results for additional markets and Australia are in their fact sheet. Goa (GOX) retains an official cadastral portal without validated anonymous bulk geometry; for Port Blair (IXZ) no operational vector was found.

## Matrix of the 20 markets

| Country / airport | Official source or access route | Geometry finding and status |
|---|---|---|
| Albania / TIA | [ASIG: cadastral parcels](https://geoportal.asig.gov.al/en/node/2843), [ATOM download](https://geoportal.asig.gov.al/sq/node/235) | Download requires registration/e-Albania; anonymous WFS indicates it is disabled. The catalogue does not prove complete coverage or a commercial licence. |
| Argentina / EZE | [GeoARBA WFS](https://geo.arba.gov.ar/geoserver/idera/wfs) (`idera:Parcela`) | Local extraction from the departures curb access with a 10 m `DWITHIN` WFS, pagination and allowed fields: 2.013/7.894/15.603/14.064 crosses for 15/30/45/60 min; 39.452 unique polygons across its four thresholds. Provincial coverage and licence pending. Excludes the fiscal field `pda`. |
| Brazil / BSB | [INCRA SIGEF](https://www.gov.br/conecta/catalogo/apis/sigef-geo), [Acervo Fundiário](https://acervofundiario.incra.gov.br/) | Certified rural data; download/API with authentication or institutional enabling. Does not include all properties or urban parcels. |
| Country G / KTI | [MLMUPC: cadastral services](https://mlmupc.gov.kh/cadastral-services/) | No anonymous national polygon endpoint was verified; the request portal requires an account. Land concessions do not replace parcels. |
| Ethiopia / BISH | [Ministry of Agriculture catalogue](https://data.moa.gov.et/dataset/?_tags_limit=0&organization=space-science-and-geospatia-institute-ssgi&q=&res_format=WFS&tags=Asia&tags=parcel_v3_test), [Ethio-NSDI](https://ethionsdi.gov.et/) | A WMS/WFS parcel candidate for Bishoft appears, but the specific URL was not resolved and GetFeature was not tested. It is not national coverage. |
| Georgia / KUT | [NSDI Geoportal](https://nsdi.gov.ge/en/geoportal) | Registered parcels visible/searchable; vector service requires a token/access. No anonymous download was confirmed. |
| India / GOX, IXZ | [BhuNaksha Goa](https://bhunaksha.goa.gov.in/bhunaksha/), [guide](https://bhunaksha.goa.gov.in/bhunaksha/docs/User%20Guide%20for%20BhuNaksha.pdf), [Dweep Bhoomi](https://dweepbhoomi.andamannicobar.gov.in/) | Goa allows visualisation and documents GeoJSON/shapefile exchange between entities, but no anonymous endpoint or commercial licence was found. In Andaman, individual record search was verified; the linked BhuNaksha map did not respond. There is no single national endpoint. |
| Kazakhstan / NQZ, ALA | [EKGN map](https://map.gov4c.kz/egkn/), [government FAQ](https://www.gov.kz/services/4009?lang=ru) | The viewer describes querying registered parcels after selecting a region; no anonymous national vector download was verified. A regional CSV without documented geometry is not useful for crossing isochrones. |
| Country A / KUL | [JUPEM NDCDB](https://sites.google.com/jupem.gov.my/jupemgeospatialwebservices/home), [FAQ](https://jupem.spab.gov.my/eApps/system/index.do?showPage=faq) | Digital cadastral base with paid access/licence for Peninsular and Labuan; Region G/Region H have different arrangements. The Region F municipal layer was not validated for the airport. |
| Moldova / RMO | [Geo Data WFS](https://geodata.gov.md/geoserver/cadastru_data/wfs?service=WFS&request=GetCapabilities), layer `cadastru_data:terenuri` | Anonymous WFS, GeoJSON, pagination, line filters `Intersects`/`DWITHIN` and polygons tested. RMO run at 10 m from the terminal access road: 1.836/5.405/11.863/21.282 matches for 15/30/45/60 min; 39.821 unique polygons. Licence pending; keep locally. |
| Morocco / AGA | [ANCFCC: cadastral plan](https://www.ancfcc.gov.ma/Plancadastralpage) | Plan query by title with identity, CAPTCHA/SMS and payment; no public spatial API or bulk vector download was verified. |
| Oman / MCT | [Muscat municipality parcels](https://geoportal.mm.gov.om/server/rest/services/SeebContract_MIL1/MapServer/11) | Municipal layer, not national; query returns `499 Token Required`. Formal access pending. |
| Panama / PTY | [ANATI BARRIDO 2025](https://sigigntg.anati.gob.pa/arcgisserver/rest/services/Hosted/BARRIDOSV2/FeatureServer/0) | Anonymous paged query and download of polygons; 641.469 records in the layer, with partial sweep coverage in several provinces. PTY extraction executed; licence pending. |
| Peru / LIM | [COFOPRI/SERFOR LOTES](https://geo.serfor.gob.pe/geoservicios/rest/services/Integracion/Int_IDE_COFOPRI/MapServer/2), [IDEP catalogue](https://www.geoidep.gob.pe/catalogo-nacional-de-servicios-web?id_institucion=219) | Partial public layer of formalised lots, 521.868 records. A broad BBOX over LIM returned data, but the 15/30 min contour returned zero. This does not mean there are no parcels in LIM. Licence pending. |
| Country F / MNL | [Geoportal Country F inventory](https://www.geoportal.gov.ph/resources/GP_DataInventory.pdf), [DENR rules](https://elibrary.judiciary.gov.ph/thebookshelf/showdocs/10/91255) | Parcel information is listed, but download requires approval/exchange agreement. No anonymous spatial query was verified. |
| Rwanda / KGL, BUG | [NLA Kigali](https://geodata.rw/server/rest/services/LAISData/Kigali_Parcels/FeatureServer/11), [NLA Bugesera](https://geodata.rw/server/rest/services/LAISData/Bugesera_Parcels/FeatureServer/0) | Anonymous geometry and active local extractions. The layers only cover their regional extents; licence and CRS require confirmation. A separate Rwamagana layer was also found, not integrated with these airports. |
| Saudi Arabia / JED | [GEOSA](https://www.geosa.gov.sa/en/Pages/nationalgeospatialplatform.aspx), [data request](https://my.gov.sa/en/services/319418) | Parcel theme described on a registered platform; no anonymous endpoint was verified. Access and written permission must be requested. |
| Country E / BKK | [MapLand Parcel API](https://data.go.th/dataset/mapland-parcel), [alternative LDD layer](https://eis.ldd.go.th/ArcGIS/rest/services/LDD_PLM_WM/FeatureServer/1) | The cadastre service requires a permission letter and API credentials. The alternative agricultural polygon layer is not a complete legal cadastre and timed out in the test. |
| Uzbekistan / TAS | [NGIS portal](https://open.ngis.uz/), [Digital Government](https://dgov.uz/uz/solution/detail/52/) | Parcel data are documented, but persistent access requires identification/contract. No anonymous national geometry endpoint was confirmed. |
| Country B / VDO | [Land information procedure](https://dichvucong.gov.vn/p/home/dvc-chi-tiet-thu-tuc-dung-chung.html?ma_thu_tuc=1.012789), VBDLIS/MPLIS systems | The flow goes through local offices and controlled access; no anonymous national vector was verified. The municipal WMS found are planning, not cadastral polygons. |

## Pilot extractions for Panama, Moldova and Argentina

The ANATI FeatureServer allows filtering by the line geometry, first retrieving matching IDs and then requesting only the allowed polygons and attributes. On 4 October 2026 the local pipeline was run from the PTY terminal access road, with Valhalla contours of 15, 30, 45 and 60 minutes and a query tolerance of 10 m. Run `18` completed correctly:

| Contour | Polygons touching the edge (10 m tolerance) |
|---:|---:|
| 15 min | 1.896 |
| 30 min | 2.813 |
| 45 min | 1.171 |
| 60 min | 400 |
| **Unique polygons** | **6.244** |

6.280 airport-contour relationships were stored with 6.244 unique geometries in `data/airport-parcels.sqlite3`; the map consumes that local database. `fid`, `cedcat`, district, corregimiento, title indicator and source area are saved. `nombre` and `cedula` are excluded; ownership was not requested. The derived area can be computed from the geometry, but it is not equivalent to a legal measurement. The layer does not prove national parcel coverage and its metadata do not publish reuse terms. Keep it local until ANATI confirms retention, redistribution and commercial use.

The Moldova WFS was tested against the real RMO geometry. Its first complete query with 10 m produced an HTTP 504 timeout because the longest line had thousands of vertices; the pipeline segments the line with overlap, counts results, pages GeoJSON and deduplicates by WFS ID. The current update for the new terminal access stored 39.821 unique polygons and 40.386 relationships per airport/threshold. Allowed attributes: `codcadastral`, `landuse`, `typeproperty` and `aria`; `description` is excluded, as it is HTML with additional text. The layer is official and its public responses do not include an identified reuse licence. Keep it local until AGCC terms are obtained.

GeoARBA was tested near EZE. Run 21, from the departures curb road entrance, stored 39.452 unique polygons and 39.574 current relationships. Counts per threshold: 2.013, 7.894, 15.603 and 14.064. Allowed fields: geometry, `cca`, `ara1`, `sag`; `pda` was excluded due to its fiscal/owner relationship. The layer represents parcels of Buenos Aires province. No explicit commercial licence was found; keep it local and request terms in writing from ARBA.

The counts are for the exact set of lines generated in that run and may change if the OSM graph, the reference point, the algorithm, the date or the tolerance change. An isochrone contour approximates driving time on the network; it does not necessarily incorporate live traffic.

## How to use the directories

- [OSINT-for-countries](https://github.com/OSINT-for-countries) is used to discover portals and authorities. Its README states that part of the information is generated with AI and must be validated; each link is checked against the official website.
- [OpenAddresses](https://github.com/openaddresses/openaddresses) maintains community source definitions, including some types of `parcels` layers; it does not automatically distribute the original data nor grant their licences. Its export API requires a token for the automated use described in its documentation. This project's sweep only inventories metadata, it does not download the parcels.
- [Open Cadastral Map / Open Maps for Europe](https://eurogeographics.org/news/ome2-adds-five-new-countries-to-final-release-of-open-cadastral-map/) helps locate European national geoportals and compare cartography; it is not a vector download source for all European cadastres.

Therefore, each country's authority is the source of truth about its parcels, coverage, currency and licence. Community directories are discovery indexes, not the source of truth for boundaries.

## Method and storage model

1. Resolve airports/projects to a reproducible point and record its source. Use the point as an operational reference; do not claim that it is vehicle access to the terminal.
2. Compute isochrones with the same profile/network and save the date, engine, configuration and geometry of each threshold.
3. For each source, record agency, layer, CRS, update date, spatial scope, semantics (cadastre, sweep, formalised lot or agricultural use), method/API, pagination, allowed attributes, licence and test evidence.
4. Intersect **the outer line** of each isochrone with the parcels. The tolerance is saved as a run parameter; a polygon that lies inside but does not touch the line does not enter this phase.
5. Download IDs first and then only the matching geometries and allowed fields. Respect authentication, pagination, quotas and official terms.
6. Persist each geometry once, with separate relationships to airport, source, contour and run. Keep the source ID and capture date; do not mix source layers with different meanings or licences.
7. Mark an empty result as “no matches in this layer and this query”, never as “no parcels”, unless the authority and coverage support that conclusion.

The structured detail of the original 20-market analysis is in [parcel-source-country-audit.json](../data/parcel-source-country-audit.json); the current connectors are in [parcel-source-adapters.json](../data/parcel-source-adapters.json). The 5 October audit passed with 1.057.689 unique geometries and 1.096.338 relationships; see the [quality report](../data/parcel-db-quality-report-2026-10-05.json). The validation of proposed URLs is in [this report](provided-endpoint-validation-2026-10-05.md). The access requirements of the original POC countries are in [the 2026-10 review](country-access-requirements-2026-10.md); additional public sources: [markets and airports](additional-open-parcel-markets.md).
