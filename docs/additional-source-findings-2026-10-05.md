# Verified additional parcel sources — 5 October 2026

This note distinguishes the integrated connectors from the new candidates. The public availability of a layer does not by itself prove that it represents all parcels or that it is ready for commercial redistribution.

## Hong Kong — integrated for HKG

The Lands Department publishes **Lot** via the [CSDI WFS 2.0](https://portal.csdi.gov.hk/server/services/common/landsd_rcd_1637217253134_22729/MapServer/WFSServer), type `csdi:Lot`. Small tests against `GetCapabilities`, `DescribeFeatureType`, `resultType=hits` and paginated GeoJSON worked anonymously. The observed schema contains the `Shape` geometry, `LotID`, `LotCSUID` and `Shape_Area`. For WGS84 the server requires BBOX in latitude/longitude axis order; the adapter queries small boxes and then locally filters the polygons against the actual line.

The adapter `hk-landsd-lot-wfs` and HKG are configured in `data/parcel-source-adapters.json`, `data/airports.json` and `data/airport-routing-origins.json`. The routing origin represents the passenger Car Park 4 access, not the airport's central reference point; Valhalla auto located it 19.2 m from a car edge. The **Lot** dataset represents parcels/lots published by the Lands Department, but it is not interpreted as a complete cadastre of every type of land unit or right. The [DATA.GOV.HK](https://data.gov.hk/en/terms-and-conditions) terms allow commercial and non-commercial reuse with attribution; the Lands Department and the Hong Kong SAR Government must be credited.

The three previous attempts via ArcGIS REST ended with HTTP 403 “Service unavailable” and did not publish partial data. The official WFS responded to a test box with 2,324 matches in `hits`; paginated samples returned distinct IDs with geometry and permitted fields. However, the full HKG extraction (run 203) also ended with HTTP 403 during the numerous spatial queries and published zero relations. The test connection does not prove that the service will tolerate downloading all lines; HKG remains incomplete and must wait for an official bulk download or for the provider to confirm the permitted access/rate.

## Australia — NSW Cadastre and Western Sydney

The SYD extractions failed twice with `ArcGIS 500: Error performing query operation` on the previous service `NSW_Cadastre_WFS/MapServer/0`. Data.NSW links to the [NSW Cadastre Web Service](https://maps.six.nsw.gov.au/arcgis/rest/services/public/NSW_Cadastre/MapServer) and declares a CC BY 3.0 Australia licence on the [dataset page](https://www.data.nsw.gov.au/data/dataset/nsw-cadastre-web-service). We verified the `Lot` layer (MapServer layer 9), its schema and an anonymous spatial query that returned 215 IDs near SYD. The new full SYD extraction finished with 21,067 unique parcels related to their four thresholds. WSI also finished (run 204), with 20,281 unique parcels and 1,623 / 7,191 / 7,641 / 4,181 relations in 15 / 30 / 45 / 60 minutes.

Western Sydney International was added to the project catalogue. The airport announced its opening to passengers for 25 October 2026 ([operator](https://www.wsiairport.com.au/)); on 5 October it was still in commissioning. The map point uses the approximate centre of the OSM airport area. The provisional car origin is at the mapped drop-off next to the terminal and snapped to an `auto` edge at 8.3 m; it must not be confused with an exact entrance or with a route already open to the public.

## United Kingdom — regional candidates

HM Land Registry offers [INSPIRE Index Polygons](https://use-land-property-data.service.gov.uk/datasets/inspire) for England and Wales, in GML files per local authority, under the Open Government Licence and with monthly updates. They are indicative extents of registered freehold property; they do not include all leaseholds and the body itself warns that they do not by themselves determine the legal extent of title. The automated portal redirected in a loop during verification, so it was not established whether the direct download requires signing in. It is not activated until a current anonymous download and the per-local-authority ingestion path are confirmed.

Registers of Scotland publishes INSPIRE polygons per registration county as a shapefile and via a view/download service. The Scottish catalogue states that there are no public access limitations, but the licence is not identified in the catalogue. The official specification states that the layer represents only part of the Land Register, excludes rights without a surface polygon and estimates that approximately 30% of Land Register titles do not appear in the layer. Review licence, redistribution permissions and coverage before automating it.

The community has the [`olizilla/inspire-polygon-list`](https://github.com/olizilla/inspire-polygon-list) package, which groups the English and Welsh download URLs. Its example of 348 files and 4.4 GB is from 2016; use it as a precedent for batch ingestion, not as a source of current links.

## South Korea — official API, registration required

The official portal publishes the national service [Cadastral Map (WMS/WFS)](https://www.data.go.kr/data/15057570/openapi.do?recommendDataYn=Y), with a declared nationwide coverage and a reuse licence with attribution. It is classified as a `LINK`-type API, not as an anonymous download endpoint; the current registration/key conditions and limits must be checked before including it in the runner. It is an interesting candidate for Korean airports, but not yet an operational connector.

## Country F — partial layer near City Z

Agency W exposes the layer [HAS_PARCELS (MapServer/2)](https://gisweb.agencyw.dost.gov.ph/arcgis/rest/services/Agency W/HAS_PARCELS/MapServer/2) with polygons and anonymous GeoJSON/BBOX query, paginated up to 1,000 results. It contains only parcels assessed in risk studies; it is not a national cadastre and a sample near Bulakan returned zero. The adapter `ph-agencyw-assessed-land-parcels` for MNL keeps geometry and identifiers and only barangay/municipality/province; it excludes `address`, `name` and `rep_by`. The metadata does not declare a licence, so use is limited to local exploration until this is clarified. Run 206 completed **73 polygons / 73 relations** on the existing contours.

## Japan — Sennan municipality next to KIX

The [MLIT parcel-boundary pilot](https://www.mlit.go.jp/tochi_fudousan_kensetsugyo/tochi_fudousan_kensetsugyo_tk17_000001_00063.html) offers anonymous download of the [Sennan GeoJSON](https://www.mlit.go.jp/tochi_fudousan_kensetsugyo/content/27228_GeoJson.zip): **64,034 municipal polygons** in EPSG:6674 (JGD2011 / Japan Plane Rectangular CS VI). The file does not carry a reliable unique ID; the adapter `jp-mlit-sennan-parcel-boundaries-2025` creates reproducible keys from district, parcel identifiers and geometric fingerprint. The extraction transforms the geometry to EPSG:4326 and saved **170 unique parcels / 175 relations** against the KIX contours: 4 / 167 / 2 / 2 in 15 / 30 / 45 / 60 minutes. The chosen origin is the T1 passenger entrance; Valhalla `auto` snapped it to a car road at 22.4 m.

The coverage is only the Sennan municipality, not nationwide Japan. The ZIP does not include a specific licence; the general [MLIT PDL 1.0](https://www.mlit.go.jp/link.html) notice was applied, with attribution and change notice, unless the dataset publishes an exception. The verified download and the count do not imply that every parcel in the municipality crosses the isochrones or that the extract is an ownership record.

## Norway — new Matrikkelen WFS for five airports

The previous INSPIRE WFS returned HTTP 502 when extracting OSL. I found the [official Matrikkelen - Eiendomskart Teig WFS](https://wfs.geonorge.no/skwms1/wfs.matrikkelen-eiendomskart-teig?service=WFS&request=GetCapabilities), also registered on [data.norge.no](https://data.norge.no/en/data-services/82e8b72d-3ad8-3f36-8c3b-5904c777bf7f/matrikkelen-eiendomskart-teig-wfs) as CC BY 4.0 open data and updated daily. I anonymously verified WFS 2.0 capabilities, `DescribeFeatureType`, BBOX `resultType=hits` and a GML page `app:Teig` next to OSL: 18 matches in the test box, with geometries and the fields `uuidTeig`, `matrikkelnummerTekst`, `kommunenavn` and `teigareal`.

The service requires omitting `outputFormat`, uses EPSG:25833 as its native CRS and returns GML in EPSG:4326 with latitude/longitude axes; the adapter converts to GeoJSON lon/lat and locally filters the edge. The catalogue describes the `teig` as parcel polygons that may be associated with several units, be in dispute or correspond to unregistered common land. They are not a declaration of owners and do not guarantee that every legal title has a geometry. The adapter reuses the layer for OSL, BGO, SVG, TOS and TRD.

## Germany — Brandenburg WFS tested for BER

The [Brandenburg INSPIRE WFS](https://inspire.brandenburg.de/services/cp_alkis_wfs) advertises `cp:CadastralParcel`, responds with GML 3.2 and covers the state; the `nationalCadastralReference` reference is the configured parcel ID. A real query near BER returned 6 features and the full extraction is in progress. The service ignores `STARTINDEX`; the connector compares `numberMatched` with the page received and subdivides the boxes when they exceed 200 parcels, with a spatial limit of 1 km² and retry caps. The state dataset is estimated at 3,146,293 features and declares the [Datenlizenz Deutschland Namensnennung 2.0](https://www.govdata.de/dl-de/by-2-0) licence. Berlin city has another [ALKIS WFS](https://gdi.berlin.de/services/wfs/alkis_flurstuecke), with the DL-DE-Zero 2.0 licence, but it does not cover BER, which is in Brandenburg.

## United States — verified regional candidates

The official municipal layer [Boston Parcels25](https://gisportal.boston.gov/arcgis/rest/services/Parcels/Parcels25/MapServer/0) is queryable without login, publishes polygons and has 98,510 features. The adapter `us-boston-parcels25` filters `MAP_PAR_ID`, `LOC_ID` and `POLY_TYPE`; run 212 completed **1,082 unique parcels** around BOS (1,081 / 9 / 9 / 9 matches per threshold). The coverage is the city of Boston, not its entire metropolitan area. The itemInfo of this layer permits public-domain data with a limitation to the cost of reproduction, but the [general Boston agreement](https://www.boston.gov/government/cabinets/innovation-and-technology/city-boston-data-license-agreement) contains internal-use restrictions: it is retained only for local research and is not redistributed until the conflict is resolved. MassGIS excludes Boston city, so it remains a complementary candidate source for neighbouring municipalities, not as primary coverage for BOS. Clark County, Nevada, returned 50 objects near LAS; San Diego County returned 12,140 near SAN. For Clark and San Diego no explicit licence was confirmed, so they remain internal candidates. References: [Clark County](https://maps.clarkcountynv.gov/arcgis/rest/services/Assessor/BOE_Parcels/FeatureServer/0), [San Diego County](https://gis-public.sandiegocounty.gov/arcgis/rest/services/PDS/ISRP_PARCELS/FeatureServer/12).

## Addresses and OpenAddresses

The OpenAddresses index is a catalogue of address sources, not a uniform global mosaic of cadastral polygons. Its files vary in coverage, schema, licence, date and downloadability. Addresses can enrich the parcels already detected through a local spatial join when the licence permits it, but a point address does not define the parcel boundary and the absence of addresses does not imply that there is no parcel. Keep addresses as an independent layer/link with provenance and date, without presenting them as official cadastral references.

The processed global download of the [OpenAddresses](https://batch.openaddresses.io/data/) portal requires an account/token according to its [API](https://github.com/openaddresses/batch/blob/master/api/API.md); “free” is not equivalent to anonymous. The ZIPs on the old site are historical and have not been updated since mid-2021. No OpenAddresses credential has been received, so no attempt is made to access it by another route. As a concrete jurisdictional pilot, the [San Francisco](https://github.com/openaddresses/openaddresses/blob/master/sources/us/ca/san_francisco.json) manifest references address sources and cadastral/building geometries; each download and licence must be validated separately before ingesting it.

The login-free alternative is regional PBF extracts from [Geofabrik](https://www.geofabrik.de/data/download.html), filtered locally by the `addr:*` tags with tools such as [osmium tags-filter](https://github.com/osmcode/osmium-tool/blob/master/man/osmium-tags-filter.md). This provides community addresses with uneven coverage, not one address per parcel. It requires preserving [attribution/ODbL](https://osmfoundation.org/wiki/Licence/Attribution_Guidelines). The database does not yet have a worldwide address download and join: the safe flow is to store them in a separate layer with source, jurisdiction, licence and date, and to associate points only when they fall within the polygon. A parcel may have several addresses or none; do not generate a legal address from a centroid or reverse geocoding. OSM and OpenAddresses are independent enrichment and do not replace the cadastral boundary.

## Sources consulted

- [HM Land Registry: INSPIRE Index Polygons](https://www.gov.uk/guidance/inspire-index-polygons-spatial-data)
- [HM Land Registry: INSPIRE download](https://use-land-property-data.service.gov.uk/datasets/inspire/download)
- [Registers of Scotland: national parcel catalogue](https://www.data.gov.uk/dataset/b6c24c13-03c0-428a-b579-36e5b0029b0a/ros-cadastral-parcels-download-service)
- [Registers of Scotland: INSPIRE specification](https://ros-inspire.themapcloud.com/assets/files/INSPIRE_dataset_specification_v1.5_March2025.pdf)
- [OpenAddresses: community list of downloads by authority](https://github.com/olizilla/inspire-polygon-list)
- [DATA.GOV.HK: dataset Lot](https://data.gov.hk/en-data/dataset/hk-landsd-openmap-landsd-lot)
- [Agency W: Hazard Assessed Land Parcels](https://gisweb.agencyw.dost.gov.ph/arcgis/rest/services/Agency W/HAS_PARCELS/MapServer)
- [Brandenburg INSPIRE WFS](https://inspire.brandenburg.de/services/cp_alkis_wfs)
- [MassGIS property-tax parcels](https://www.mass.gov/info-details/massgis-data-property-tax-parcels)
- [Boston Parcels25 MapServer](https://gisportal.boston.gov/arcgis/rest/services/Parcels/Parcels25/MapServer/0)
- [MLIT Sennan pilot data and download](https://www.mlit.go.jp/tochi_fudousan_kensetsugyo/tochi_fudousan_kensetsugyo_tk17_000001_00063.html)
- [MLIT data use notice](https://www.mlit.go.jp/link.html)
- [OpenAddresses API](https://github.com/openaddresses/batch/blob/master/api/API.md)
- [Geofabrik regional OSM extracts](https://www.geofabrik.de/data/download.html)
