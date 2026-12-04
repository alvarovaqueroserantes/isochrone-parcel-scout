const COLORS = ['#4c78a8', '#36a66b', '#e6a23c', '#dc604d', '#8e6bbd', '#64748b'];
const $ = (id) => document.getElementById(id);
let airports = [];
let projects = [];
let allPoints = [];
let sourceRegistry = null;
let activePoint = null;
let activeFilter = 'all';
let markers = new Map();
let contourFeatures = [];
let parcelInput = [];
let parcelSourceName = '';
let parcelRows = [];
let parcelTotal = 0;
let parcelMode = 'automatic';
let parcelDisplayEnabled = true;
let parcelRequestSequence = 0;
let selectedPointSequence = 0;
let isochroneLayer = null;
let parcelLayer = null;
let contourLines = [];

const map = L.map('map', { zoomControl: true, worldCopyJump: true, preferCanvas: true }).setView([22, 18], 2);
L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
  maxZoom: 19,
  attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
}).addTo(map);
const airportLayer = L.layerGroup().addTo(map);

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
}

function statusLabel(point) {
  if (point.status === 'construction') return 'Under construction';
  if (point.status === 'new_airport') return 'New airport';
  if (point.status === 'study') return 'Under study';
  return 'Operational';
}

function routingOrigin(point) {
  const origin = point?.routing_origin;
  if (origin && Number.isFinite(Number(origin.lat)) && Number.isFinite(Number(origin.lon))) return origin;
  return { lat: point.lat, lon: point.lon, type: 'airport_reference_point', name: 'Airport reference point (no verified access)', routing_enabled: false };
}

function pendingSourceText(point) {
  const pending = sourceRegistry?.pending_by_airport?.[point?.id];
  if (!pending) return `No automatic adapter for ${point?.country || 'this market'}. Results are saved when a verified vector source exists.`;
  const action = pending.required_action ? ` ${pending.required_action}` : '';
  return `${pending.dataset}: acceso pendiente. ${pending.reason || ''}${action}`.trim();
}

function markerClass(point, selected) {
  const status = point.status === 'operational' ? 'operational' : point.status;
  return `airport-pin ${status} ${selected ? 'active' : ''}`;
}

function markerIcon(point, selected) {
  return L.divIcon({
    className: 'airport-div-icon',
    html: `<div class="${markerClass(point, selected)}"></div>`,
    iconSize: [17, 17],
    iconAnchor: [8.5, 8.5]
  });
}

function popupHtml(point) {
  const origin = routingOrigin(point);
  const sourceUrl = origin.source_url || origin.road_url || origin.terminal_url || point.source;
  const source = sourceUrl ? `<div class="popup-line"><a href="${escapeHtml(sourceUrl)}" target="_blank" rel="noreferrer">Origin source ↗</a></div>` : '';
  const originName = origin.name || origin.type || 'Origin point';
  const confidence = origin.confidence === 'low' ? ' · provisional' : '';
  return `<div class="airport-popup"><strong>${escapeHtml(point.name)}</strong><div class="popup-line">${escapeHtml(point.city)} · ${escapeHtml(point.country)}</div><div class="popup-line">Car origin: ${escapeHtml(originName)}${confidence}</div><span class="popup-badge">${escapeHtml(statusLabel(point))}</span>${source}</div>`;
}

function addMarkers() {
  airportLayer.clearLayers();
  markers.clear();
  allPoints.forEach((point) => {
    const origin = routingOrigin(point);
    const marker = L.marker([origin.lat, origin.lon], { icon: markerIcon(point, activePoint?.id === point.id), title: `${point.name} · ${origin.name || 'trip origin'} · ${point.country}` });
    marker.bindPopup(popupHtml(point));
    marker.on('click', () => selectPoint(point, false));
    marker.addTo(airportLayer);
    markers.set(point.id, marker);
  });
}

function renderAirportList() {
  const query = $('airport-search').value.trim().toLocaleLowerCase('es');
  const filtered = allPoints.filter((point) => {
    const isProject = point.status !== 'operational';
    const matchesFilter = activeFilter === 'all' || (activeFilter === 'operational' ? !isProject : isProject);
    const haystack = `${point.name} ${point.city} ${point.country} ${point.iata || ''} ${point.icao || ''}`.toLocaleLowerCase('es');
    return matchesFilter && haystack.includes(query);
  });
  $('visible-count').textContent = String(filtered.length);
  $('airport-list').replaceChildren();
  filtered.forEach((point) => {
    const item = document.createElement('div');
    item.className = `airport-item ${activePoint?.id === point.id ? 'selected' : ''}`;
    item.setAttribute('role', 'option');
    item.setAttribute('aria-selected', String(activePoint?.id === point.id));
    const markerKind = point.status === 'operational' ? '' : point.status === 'new_airport' ? 'new' : 'project';
    const code = point.iata || 'PROY';
    const badge = point.status === 'operational' ? '' : `<div class="item-status ${point.status === 'new_airport' ? 'new' : ''}">${escapeHtml(statusLabel(point))}</div>`;
    item.innerHTML = `<span class="item-marker ${markerKind}"></span><div class="item-text"><div class="item-name">${escapeHtml(point.name)}</div><div class="item-location">${escapeHtml(point.city)} · ${escapeHtml(point.country)}</div>${badge}</div><span class="item-code">${escapeHtml(code)}</span>`;
    item.addEventListener('click', () => selectPoint(point, true));
    $('airport-list').append(item);
  });
  if (!filtered.length) $('airport-list').innerHTML = '<div class="active-meta" style="padding:12px 8px">No matches.</div>';
}

function selectPoint(point, panToPoint) {
  activePoint = point;
  selectedPointSequence += 1;
  parcelRequestSequence += 1;
  parcelMode = 'automatic';
  parcelDisplayEnabled = true;
  contourFeatures = [];
  contourLines = [];
  parcelInput = [];
  parcelRows = [];
  parcelTotal = 0;
  parcelSourceName = '';
  if (isochroneLayer) map.removeLayer(isochroneLayer);
  if (parcelLayer) map.removeLayer(parcelLayer);
  isochroneLayer = null;
  parcelLayer = null;
  renderParcelTable();
  $('active-title').textContent = point.name;
  $('active-meta').textContent = `${point.city} · ${point.country} · ${point.iata || statusLabel(point)}`;
  const origin = routingOrigin(point);
  const sourceLink = $('active-source');
  const sourceUrl = origin.source_url || origin.road_url || origin.terminal_url || point.source;
  sourceLink.hidden = !sourceUrl;
  if (sourceUrl) sourceLink.href = sourceUrl;
  const originNote = point.routing_origin
    ? `Car origin: ${origin.name || origin.type || 'Configured point'}${origin.confidence ? ` · confidence ${origin.confidence}` : ''}${origin.notes ? ` · ${origin.notes}` : ''}`
    : `Provisional origin: ${point.precision || 'airport reference point'}`;
  $('precision-note').hidden = false;
  $('precision-note').textContent = originNote;
  const routeEnabled = origin.routing_enabled !== false;
  $('calculate-button').disabled = !routeEnabled;
  $('route-error').textContent = routeEnabled ? '' : (origin.notes || 'No validated vehicular access to a terminal or parking; an isochrone will not be calculated from the airport center.');
  $('route-error').hidden = routeEnabled;
  $('auto-source-status').textContent = `Loading saved parcels for ${point.id}…`;
  renderAirportList();
  addMarkers();
  if (panToPoint || map.getZoom() < 8) map.flyTo([origin.lat, origin.lon], Math.max(map.getZoom(), 8), { duration: 0.7 });
  window.setTimeout(() => loadSavedParcelData(selectedPointSequence), 350);
}

function contourValue(feature) {
  const props = feature?.properties || {};
  return Number(props.contour ?? props.time ?? props.minutes ?? props.value);
}

function colorForContour(value, sortedContours) {
  const index = Math.max(0, sortedContours.indexOf(Number(value)));
  return COLORS[index % COLORS.length];
}

function polygonBoundaryLine(feature) {
  const extracted = turf.polygonToLine(feature);
  const features = extracted.type === 'FeatureCollection' ? extracted.features : [extracted];
  const lines = [];
  features.forEach((item) => {
    if (item.geometry.type === 'LineString') lines.push(item.geometry.coordinates);
    if (item.geometry.type === 'MultiLineString') lines.push(...item.geometry.coordinates);
  });
  return turf.multiLineString(lines, feature.properties || {});
}

function renderIsochrones(result, contourTimes) {
  if (isochroneLayer) map.removeLayer(isochroneLayer);
  contourFeatures = (result.features || []).filter((feature) => feature.geometry && ['Polygon', 'MultiPolygon'].includes(feature.geometry.type));
  const sortedTimes = [...contourTimes].sort((a, b) => a - b);
  if (!contourFeatures.length) throw new Error('Valhalla returned no polygons for this point. Check the coordinate or the road graph.');
  contourLines = window.turf
    ? contourFeatures.map((feature) => ({ time: contourValue(feature), line: polygonBoundaryLine(feature) })).sort((a, b) => a.time - b.time)
    : [];
  const ordered = [...contourFeatures].sort((a, b) => contourValue(b) - contourValue(a));
  isochroneLayer = L.geoJSON({ type: 'FeatureCollection', features: ordered }, {
    style: (feature) => {
      const time = contourValue(feature);
      return { color: colorForContour(time, sortedTimes), weight: 2, opacity: 0.92, fillOpacity: 0.1, fillColor: colorForContour(time, sortedTimes) };
    },
    onEachFeature: (feature, layer) => {
      const time = contourValue(feature);
      layer.bindTooltip(`${time} min`, { sticky: true, className: 'map-iso-label' });
    }
  }).addTo(map);
  const bounds = isochroneLayer.getBounds();
  if (bounds.isValid()) map.fitBounds(bounds, { padding: [38, 38], maxZoom: 11 });
  renderParcels();
}

function parcelIdentifier(feature, index) {
  const properties = feature.properties || {};
  return properties._parcel_source_key ?? properties.upi ?? properties.id ?? properties.parcel_id ?? properties.parcelId ?? properties.cadastre_id ?? properties.cca ?? properties.ref ?? properties.reference ?? feature.id ?? `feature-${index + 1}`;
}

function parcelLocation(feature) {
  const p = feature.properties || {};
  const value = p.municipality ?? p.municipio ?? p.district ?? p.locality ?? p.localidad ?? p.admin ?? p.region ?? p.land_use ?? p.landuse ?? p.zone ?? p.category;
  return value == null ? '—' : String(value);
}

function featureThresholds(parcel, targetContours) {
  const saved = parcel?.properties?._parcel_thresholds;
  if (Array.isArray(saved)) return saved.map(Number).filter(Number.isFinite).sort((a, b) => a - b);
  if (!window.turf || !contourLines.length) return [];
  const matches = [];
  for (const contour of targetContours) {
    try {
      if (contour.target && turf.booleanIntersects(parcel, contour.target)) matches.push(contour.time);
    } catch (_) {
      // Malformed source geometries stay out of the contour match.
    }
  }
  return matches;
}

function contourSearchGeometry(line, toleranceM) {
  if (toleranceM <= 0) return line;
  try {
    return turf.buffer(line, toleranceM / 1000, { units: 'kilometers', steps: 2 }) || line;
  } catch (_) {
    return line;
  }
}

function featureCenter(feature) {
  try {
    const point = turf.pointOnFeature(feature);
    const [lon, lat] = point.geometry.coordinates;
    return `${lat.toFixed(5)}, ${lon.toFixed(5)}`;
  } catch (_) {
    return '—';
  }
}

function renderParcelTable() {
  const body = $('parcel-table-body');
  body.replaceChildren();
  $('parcel-count').textContent = parcelTotal > parcelRows.length
    ? `${parcelRows.length.toLocaleString('es-ES')} / ${parcelTotal.toLocaleString('es-ES')}`
    : String(parcelRows.length);
  $('parcel-source-label').textContent = parcelSourceName || 'No source loaded';
  $('export-csv-button').disabled = parcelRows.length === 0;
  if (!parcelRows.length) {
    body.innerHTML = '<tr class="empty-row"><td colspan="5"><div class="empty-state"><span class="empty-icon">▧</span><strong>Parcels touching the contours will appear here</strong><span>Only parcels that cross each time line are listed, not all interior parcels.</span></div></td></tr>';
    const toleranceM = Math.max(0, Number.parseFloat($('touch-tolerance').value) || 0);
    $('table-footnote').textContent = parcelInput.length && contourLines.length
      ? `No parcels touch the loaded contours within a tolerance of ${toleranceM} m.`
      : ($('auto-source-status').textContent || 'Parcels touching an isochrone line are listed; interior parcels that do not reach the edge are excluded.');
    return;
  }
  const fragment = document.createDocumentFragment();
  const visibleRows = parcelRows.slice(0, 500);
  visibleRows.forEach((row) => {
    const tr = document.createElement('tr');
    tr.innerHTML = `<td class="parcel-id">${escapeHtml(row.id)}</td><td>${row.areaHa == null ? '—' : `${row.areaHa.toLocaleString('es-ES', { maximumFractionDigits: 2 })} ha`}</td><td><span class="band-pill">${escapeHtml(row.thresholds.map((value) => `${value} min`).join(' · '))}</span></td><td>${escapeHtml(row.center)}</td><td>${escapeHtml(row.origin)}</td>`;
    fragment.append(tr);
  });
  body.append(fragment);
  const toleranceM = Math.max(0, Number.parseFloat($('touch-tolerance').value) || 0);
  const total = Math.max(parcelTotal, parcelRows.length);
  const loadedLabel = parcelRows.length < total ? ` ${parcelRows.length.toLocaleString('es-ES')} de ${total.toLocaleString('es-ES')}` : ` ${total.toLocaleString('es-ES')}`;
  $('table-footnote').textContent = parcelRows.length > 500 || parcelRows.length < total
    ? `Showing 500 rows of${loadedLabel} parcels in the visible area. Zoom in to load more geometries; the local database keeps the total. Tolerance: ${toleranceM} m.`
    : `Intersection with the isochrone lines, with a geometric tolerance of ${toleranceM} m. A parcel may touch several thresholds. Area calculated from the geometry; does not validate ownership or legal boundaries.`;
}

function renderParcels() {
  parcelRows = [];
  if (parcelLayer) map.removeLayer(parcelLayer);
  if (parcelInput.length && (contourFeatures.length || parcelMode === 'automatic') && window.turf) {
    const matched = [];
    const toleranceM = Math.max(0, Math.min(100, Number.parseFloat($('touch-tolerance').value) || 0));
    const targetContours = contourLines.map((contour) => ({
      time: contour.time,
      target: contourSearchGeometry(contour.line, toleranceM)
    }));
    parcelInput.forEach((feature, index) => {
      const thresholds = featureThresholds(feature, targetContours);
      if (!thresholds.length) return;
      let areaHa = Number.isFinite(feature.properties?._parcel_area_ha) ? feature.properties._parcel_area_ha : null;
      if (areaHa == null) {
        try { areaHa = turf.area(feature) / 10000; } catch (_) { /* preserve ID even if area is unavailable */ }
      }
      matched.push({
        id: String(parcelIdentifier(feature, index)),
        areaHa,
        thresholds,
        center: featureCenter(feature),
        origin: String(feature.properties?._parcel_source_name ?? feature.properties?.source ?? feature.properties?.dataset ?? parcelSourceName),
        feature
      });
    });
    parcelRows = matched;
    if (parcelMode !== 'automatic') parcelTotal = matched.length;
    const sortedTimes = [...new Set(contourFeatures.map(contourValue))].sort((a, b) => a - b);
    const geojson = { type: 'FeatureCollection', features: matched.map((row) => row.feature) };
    if (matched.length) {
      parcelLayer = L.geoJSON(geojson, {
        style: (feature) => {
          const threshold = matched.find((row) => row.feature === feature)?.thresholds[0];
          const color = colorForContour(threshold, sortedTimes);
          return { color, weight: 1.2, opacity: 0.8, fillColor: color, fillOpacity: 0.22 };
        },
        onEachFeature: (feature, layer) => {
          const row = matched.find((item) => item.feature === feature);
          if (row) layer.bindPopup(`<strong>${escapeHtml(row.id)}</strong><div class="popup-line">${row.areaHa == null ? 'Area not calculated' : `${row.areaHa.toLocaleString('es-ES', { maximumFractionDigits: 2 })} ha`} · contour(s): ${escapeHtml(row.thresholds.map((value) => `${value} min`).join(', '))}</div>`);
        }
      }).addTo(map);
    }
  }
  renderParcelTable();
}

async function calculateIsochrones() {
  if (!activePoint) return;
  const origin = routingOrigin(activePoint);
  if (origin.routing_enabled === false) {
    $('route-error').textContent = origin.notes || 'No validated vehicular access to a terminal or parking for this point.';
    $('route-error').hidden = false;
    return;
  }
  const inputs = [...document.querySelectorAll('.contour-input')];
  const contourTimes = [...new Set(inputs.map((input) => Number.parseInt(input.value.trim(), 10)).filter((value) => Number.isInteger(value) && value > 0 && value <= 180))].sort((a, b) => a - b);
  if (!contourTimes.length) {
    $('route-error').textContent = 'Enter at least one time between 1 and 180 minutes.';
    $('route-error').hidden = false;
    return;
  }
  const button = $('calculate-button');
  button.disabled = true;
  button.classList.add('loading');
  button.innerHTML = '<span aria-hidden="true">◌</span> Calculating…';
  $('route-error').hidden = true;
  try {
    const response = await fetch('/api/isochrone', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ lat: origin.lat, lon: origin.lon, contours: contourTimes })
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error ? `${result.error}${result.detail ? `\n${result.detail}` : ''}` : `HTTP error ${response.status}`);
    renderIsochrones(result, contourTimes);
    await extractAutomaticParcels();
  } catch (error) {
    $('route-error').textContent = `${error.message}\nCheck the internet connection and the airport location.`;
    $('route-error').hidden = false;
  } finally {
    button.disabled = !activePoint || routingOrigin(activePoint).routing_enabled === false;
    button.classList.remove('loading');
    button.innerHTML = '<span aria-hidden="true">⌖</span> Calculate isochrones';
  }
}

function loadParcels(file) {
  parcelMode = 'manual';
  parcelDisplayEnabled = false;
  const reader = new FileReader();
  reader.onload = () => {
    try {
      const parsed = JSON.parse(reader.result);
      if (parsed.type !== 'FeatureCollection' || !Array.isArray(parsed.features)) throw new Error('The file must be a GeoJSON FeatureCollection.');
      parcelInput = parsed.features.filter((feature) => feature?.geometry && ['Polygon', 'MultiPolygon'].includes(feature.geometry.type));
      parcelSourceName = file.name;
      parcelTotal = parcelInput.length;
      $('import-status').textContent = `${parcelInput.length.toLocaleString('es-ES')} polygon geometries · ${file.name}`;
      $('auto-source-status').textContent = 'Showing the manually loaded GeoJSON file.';
      if (!parcelInput.length) throw new Error('No polygons were found in the GeoJSON.');
      if (!window.turf) throw new Error('Could not load Turf.js. Check your internet connection.');
      renderParcels();
    } catch (error) {
      parcelInput = [];
      parcelSourceName = '';
      parcelTotal = 0;
      $('import-status').textContent = 'Could not import the file';
      $('route-error').textContent = error.message;
      $('route-error').hidden = false;
      renderParcels();
    }
  };
  reader.readAsText(file);
}

function parcelViewBboxes(bounds) {
  const west = Number(bounds.getWest());
  const east = Number(bounds.getEast());
  const south = Math.max(-90, Number(bounds.getSouth()));
  const north = Math.min(90, Number(bounds.getNorth()));
  const width = east - west;
  if (![west, east, south, north, width].every(Number.isFinite) || width <= 0 || south > north) return [];
  if (width >= 360) return [[-180, south, 180, north]];

  const normalizedWest = ((west + 180) % 360 + 360) % 360 - 180;
  const normalizedEast = normalizedWest + width;
  if (normalizedEast <= 180) return [[normalizedWest, south, normalizedEast, north]];
  return [
    [normalizedWest, south, 180, north],
    [-180, south, normalizedEast - 360, north]
  ];
}

async function loadSavedParcelData(expectedSelection = selectedPointSequence) {
  if (!activePoint || parcelMode !== 'automatic' || !parcelDisplayEnabled) return;
  const requestSequence = ++parcelRequestSequence;
  const bboxes = parcelViewBboxes(map.getBounds());
  const toleranceM = Math.max(0, Math.min(100, Number.parseFloat($('touch-tolerance').value) || 0));
  try {
    const queryBboxes = bboxes.length ? bboxes : [null];
    const responses = await Promise.all(queryBboxes.map(async (bbox) => {
      const query = new URLSearchParams({
        airport_id: activePoint.id,
        tolerance_m: String(toleranceM),
        limit: '5000'
      });
      if (bbox) query.set('bbox', bbox.join(','));
      const response = await fetch(`/api/parcel-data?${query}`);
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || `HTTP error ${response.status}`);
      return data;
    }));
    const data = responses[0];
    if (responses.length > 1) {
      const features = new Map();
      responses.flatMap((result) => result.feature_collection?.features || []).forEach((feature) => {
        features.set(feature.id ?? JSON.stringify(feature.geometry), feature);
      });
      data.feature_collection = { ...data.feature_collection, features: [...features.values()] };
      data.visible_total = responses.reduce((sum, result) => sum + (Number(result.visible_total) || 0), 0);
      data.truncated = responses.some((result) => result.truncated);
      data.loaded = data.feature_collection.features.length;
    }
    if (requestSequence !== parcelRequestSequence || expectedSelection !== selectedPointSequence || !activePoint) return;
    parcelSourceName = data.source_name || data.source?.dataset || '';
    parcelInput = data.feature_collection?.features || [];
    parcelTotal = Number(data.total) || 0;
    if (!contourFeatures.length && data.contours?.length) {
      const times = data.contours.map((feature) => contourValue(feature));
      renderIsochrones({ features: data.contours }, times);
    }
    if (parcelTotal) {
      const dataset = data.source?.dataset || parcelSourceName || 'Saved source';
      $('auto-source-status').textContent = `${dataset}: ${parcelTotal.toLocaleString('es-ES')} unique parcels saved for ${activePoint.id}; ${Number(data.visible_total || 0).toLocaleString('es-ES')} in this view, ${parcelInput.length.toLocaleString('es-ES')} geometries loaded${data.truncated ? ' (zoom in to see more)' : ''}.`;
    } else if (!data.source) {
      $('auto-source-status').textContent = pendingSourceText(activePoint);
    } else {
      $('auto-source-status').textContent = `${data.source.dataset}: no saved results yet for ${activePoint.id}. Calculate the isochrones to run the spatial query.`;
    }
    $('import-status').textContent = parcelTotal
      ? `${parcelTotal.toLocaleString('es-ES')} parcels saved in the local database`
      : 'No saved parcel results for this selection';
    renderParcels();
  } catch (error) {
    if (requestSequence !== parcelRequestSequence || expectedSelection !== selectedPointSequence) return;
    $('auto-source-status').textContent = `Could not load the saved parcels: ${error.message}`;
  }
}

async function extractAutomaticParcels() {
  if (!activePoint || !contourFeatures.length) return;
  const selectionAtStart = selectedPointSequence;
  parcelMode = 'automatic';
  parcelDisplayEnabled = true;
  parcelRequestSequence += 1;
  const toleranceM = Math.max(0, Math.min(100, Number.parseFloat($('touch-tolerance').value) || 0));
  const contours = contourFeatures.map((feature) => ({
    minutes: Math.round(contourValue(feature)),
    geometry: feature.geometry
  }));
  $('auto-source-status').textContent = `Querying ${activePoint.country}; only parcels that touch the lines are saved…`;
  $('import-status').textContent = 'Spatial extraction in progress…';
  $('calculate-button').innerHTML = '<span aria-hidden="true">◌</span> Extracting parcels…';
  try {
    const response = await fetch('/api/parcels/extract', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ airport_id: activePoint.id, tolerance_m: toleranceM, contours, routing_origin: routingOrigin(activePoint) })
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || `HTTP error ${response.status}`);
    if (selectionAtStart !== selectedPointSequence || !activePoint) return;
    if (result.status === 'no_source') {
      $('auto-source-status').textContent = pendingSourceText(activePoint);
    } else {
      const counts = (result.by_contour || []).map((item) => `${item.minutes} min: ${item.matched_parcels.toLocaleString('es-ES')}`).join(' · ');
      $('auto-source-status').textContent = `${result.source_name || result.provider || 'Parcel source'} · ${counts || 'query completed'}. ${result.license_status || 'Review the source reuse conditions.'}`;
    }
    await loadSavedParcelData(selectionAtStart);
  } catch (error) {
    if (selectionAtStart !== selectedPointSequence) return;
    $('auto-source-status').textContent = `The isochrone is calculated, but parcel extraction failed: ${error.message}`;
    $('import-status').textContent = 'Parcel extraction not completed';
  }
}

function exportCsv() {
  if (!parcelRows.length) return;
  const columns = ['reference', 'area_ha', 'isochrones_touched_min', 'center_lat_lon', 'origin'];
  const quote = (value) => `"${String(value ?? '').replaceAll('"', '""')}"`;
  const lines = [columns.map(quote).join(',')];
  parcelRows.forEach((row) => lines.push([row.id, row.areaHa, row.thresholds.join('|'), row.center, row.origin].map(quote).join(',')));
  const blob = new Blob(['\ufeff' + lines.join('\r\n')], { type: 'text/csv;charset=utf-8' });
  const link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  link.download = `parcels-${activePoint?.id || 'airport'}.csv`;
  link.click();
  URL.revokeObjectURL(link.href);
}

async function init() {
  try {
    const [airportResponse, projectResponse, originResponse] = await Promise.all([
      fetch('data/airports.json'),
      fetch('data/projects.json'),
      fetch('data/airport-routing-origins.json')
    ]);
    airports = await airportResponse.json();
    projects = await projectResponse.json();
    const originData = await originResponse.json();
    const origins = new Map((originData.origins || []).map((origin) => [origin.airport_id, origin]));
    allPoints = [...airports, ...projects].map((point) => ({ ...point, routing_origin: origins.get(point.id) || null }));
    $('count-all').textContent = String(allPoints.length);
    const countryCount = new Set(allPoints.map((point) => point.country)).size;
    $('map-title').textContent = `${countryCount} markets · ${airports.length} airports · ${projects.length} projects`;
    addMarkers();
    renderAirportList();
    try {
      sourceRegistry = await fetch('/api/parcel-sources').then((response) => response.json());
      $('auto-source-status').textContent = `Automatic extraction active in ${sourceRegistry.active_country_count} markets (${sourceRegistry.active_source_count} layers); ${sourceRegistry.candidate_count} sources pending access or evaluation. Only isochrone contours are queried.`;
    } catch (_) {
      $('auto-source-status').textContent = 'Could not query the parcel adapter registry.';
    }
    try {
      const [targetAudit, globalAudit] = await Promise.all([
        fetch('data/openaddresses-parcel-sources.json').then((response) => response.json()),
        fetch('data/openaddresses-global-parcel-sources.json').then((response) => response.json()),
      ]);
      const targetDefinitions = targetAudit.source_definitions_scanned || 0;
      const targetParcelLayers = targetAudit.parcel_layers_found || 0;
      const globalParcelLayers = globalAudit.parcel_layers_found || 0;
      const globalCountryCount = Object.keys(globalAudit.parcel_layers_by_country_code || {}).length;
      const globalNonUSLayers = Object.entries(globalAudit.parcel_layers_by_country_code || {})
        .filter(([countryCode]) => countryCode !== 'us')
        .reduce((total, [, count]) => total + count, 0);
      $('source-audit').textContent = `OpenAddresses target: ${targetDefinitions} definitions; ${targetParcelLayers} declared parcel layers. Global: ${globalParcelLayers} references across ${globalCountryCount} codes (${globalNonUSLayers} outside the US). Metadata index: check coverage and license.`;
    } catch (_) {
      $('source-audit').textContent = 'Could not load the OpenAddresses inventories. See README.md.';
    }
    const status = document.querySelector('.network-status');
    try {
      const health = await fetch('/api/health').then((response) => response.json());
      status.classList.add('ready');
      $('service-status').textContent = health.ok ? 'Routing engine ready' : 'Routing engine unavailable';
    } catch (_) {
      status.classList.add('error');
      $('service-status').textContent = 'Local server unavailable';
    }
    try {
      const summary = await fetch('/api/parcel-summary').then((response) => response.json());
      const savedPoint = summary.airports?.map((item) => allPoints.find((point) => point.id === item.airport_id)).find(Boolean);
      if (savedPoint) selectPoint(savedPoint, true);
    } catch (_) { /* the dashboard can still run before its first parcel extraction */ }
  } catch (error) {
    $('airport-list').innerHTML = `<div class="active-meta">Could not load the data: ${escapeHtml(error.message)}</div>`;
  }
}

document.querySelectorAll('.filter-button').forEach((button) => button.addEventListener('click', () => {
  document.querySelectorAll('.filter-button').forEach((item) => item.classList.remove('active'));
  button.classList.add('active');
  activeFilter = button.dataset.filter;
  renderAirportList();
}));
$('airport-search').addEventListener('input', renderAirportList);
$('calculate-button').addEventListener('click', calculateIsochrones);
$('parcel-file').addEventListener('change', (event) => {
  const file = event.target.files?.[0];
  if (file) loadParcels(file);
  event.target.value = '';
});
$('touch-tolerance').addEventListener('change', () => {
  if (parcelMode === 'automatic' && contourFeatures.length) extractAutomaticParcels();
  else renderParcels();
});
$('export-csv-button').addEventListener('click', exportCsv);
$('show-all-button').addEventListener('click', () => map.flyTo([22, 18], 2, { duration: 0.7 }));
$('clear-iso-button').addEventListener('click', () => {
  parcelDisplayEnabled = false;
  parcelRequestSequence += 1;
  if (isochroneLayer) map.removeLayer(isochroneLayer);
  if (parcelLayer) map.removeLayer(parcelLayer);
  isochroneLayer = null;
  parcelLayer = null;
  contourFeatures = [];
  contourLines = [];
  parcelInput = [];
  parcelRows = [];
  parcelTotal = 0;
  renderParcelTable();
});
let parcelMapMoveTimer = null;
map.on('moveend', () => {
  if (!activePoint || !parcelDisplayEnabled || parcelMode !== 'automatic') return;
  window.clearTimeout(parcelMapMoveTimer);
  parcelMapMoveTimer = window.setTimeout(() => loadSavedParcelData(selectedPointSequence), 240);
});
document.addEventListener('keydown', (event) => {
  if (event.key === '/' && !['INPUT', 'TEXTAREA'].includes(document.activeElement.tagName)) {
    event.preventDefault();
    $('airport-search').focus();
  }
});
init();
