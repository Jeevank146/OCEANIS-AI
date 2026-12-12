import React, { useState, useEffect, useRef } from 'react';
import { useLocationContext } from '../../context/LocationContext';
import { fetchMapLayerGeoJSON, type GeoJSONFeatureCollection } from '../../services/api';
import L from 'leaflet';
import 'leaflet/dist/leaflet.css';
import './LiveOceanMap.css';

export type MapLayer =
  | 'fishing_zones'
  | 'sst'
  | 'chlorophyll'
  | 'waves'
  | 'wind'
  | 'currents'
  | 'hazard_zones'
  | 'territorial_eez'
  | 'protected_areas'
  | 'bathymetry'
  | 'ports';

interface MapLayerConfig {
  id: MapLayer;
  label: string;
  category: 'Fisheries' | 'Raster' | 'Dynamics' | 'Safety' | 'Geofence' | 'Infrastructure';
  legendTitle: string;
  legendScale: string[];
  unit: string;
}

const mapLayers: MapLayerConfig[] = [
  { id: 'fishing_zones', label: 'Fishing Zones (PFZ)', category: 'Fisheries', legendTitle: 'Dynamic Fishing Suitability', legendScale: ['Unsuitable', 'Low', 'Moderate', 'High Potential'], unit: 'Score' },
  { id: 'sst', label: 'SST Radiometry', category: 'Raster', legendTitle: 'Sea Surface Temp (°C)', legendScale: ['26.0°C', '27.5°C', '28.8°C', '30.2°C'], unit: '°C' },
  { id: 'chlorophyll', label: 'Chlorophyll-a', category: 'Raster', legendTitle: 'Chlorophyll-a Bio-Optics', legendScale: ['0.1 mg/m³', '0.5 mg/m³', '1.5 mg/m³', '3.0+ mg/m³'], unit: 'mg/m³' },
  { id: 'waves', label: 'Wave Fields', category: 'Dynamics', legendTitle: 'Significant Wave Height', legendScale: ['0.5 m', '1.0 m', '1.6 m', '2.4+ m'], unit: 'm' },
  { id: 'wind', label: 'Wind Vectors', category: 'Dynamics', legendTitle: 'Surface Wind Velocity', legendScale: ['5 kts', '12 kts', '20 kts', '30+ kts'], unit: 'kts' },
  { id: 'currents', label: 'Ocean Currents', category: 'Dynamics', legendTitle: 'Surface Current Drift', legendScale: ['0.2 kts', '0.5 kts', '1.0 kts', '1.8+ kts'], unit: 'kts' },
  { id: 'hazard_zones', label: 'Hazard & Squall Buffers', category: 'Safety', legendTitle: 'Safety & Hazard Advisories', legendScale: ['Safe', 'Caution', 'Warning', 'Critical'], unit: 'Alert' },
  { id: 'territorial_eez', label: '12 NM & 200 NM EEZ', category: 'Geofence', legendTitle: 'UNCLOS Maritime Limits', legendScale: ['Baseline', '12 NM Terr', '24 NM Contig', '200 NM EEZ'], unit: 'Limit' },
  { id: 'protected_areas', label: 'Protected Marine Zones', category: 'Geofence', legendTitle: 'Marine Biosphere & Sanctuaries', legendScale: ['Open', 'Buffer', 'Restricted', 'Sanctuary'], unit: 'Zone' },
  { id: 'bathymetry', label: 'Depth Bathymetry', category: 'Geofence', legendTitle: 'GEBCO Shelf Isobaths', legendScale: ['20m', '50m', '100m', '200m Shelf'], unit: 'Depth' },
  { id: 'ports', label: 'Ports & Refuges', category: 'Infrastructure', legendTitle: 'PostGIS Maritime Ports', legendScale: ['Major Port', 'Fishing Harbor', 'Nearest Haven'], unit: 'Facility' },
];

export interface LiveOceanMapProps {
  showHeader?: boolean;
}

function formatTimestampShort(iso?: string): string {
  if (!iso) return 'Live Sync';
  try {
    const d = new Date(iso);
    if (isNaN(d.getTime())) return iso;
    return d.toISOString().replace('T', ' ').slice(0, 16) + ' UTC';
  } catch {
    return iso;
  }
}

export const LiveOceanMap: React.FC<LiveOceanMapProps> = ({ showHeader = false }) => {
  const { selectedLocation, validateAndSetCoordinates, isValidating, activeValidation } = useLocationContext();
  const [activeLayer, setActiveLayer] = useState<MapLayer>('fishing_zones');
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [isLayerLoading, setIsLayerLoading] = useState(false);
  const [layerMeta, setLayerMeta] = useState<GeoJSONFeatureCollection['metadata'] | null>(null);

  const mapContainerRef = useRef<HTMLDivElement | null>(null);
  const mapInstanceRef = useRef<L.Map | null>(null);
  const markerRef = useRef<L.Marker | null>(null);
  const overlayLayerGroupRef = useRef<L.LayerGroup | null>(null);

  const isInland = Boolean(
    activeValidation && (activeValidation.status === 'INLAND' || activeValidation.is_coastal === false || activeValidation.is_marine === false)
  );

  const isOffshoreDomain = Boolean(
    (!selectedLocation?.is_coastal && selectedLocation?.distance_to_coast_km && selectedLocation.distance_to_coast_km > 20.0) ||
    (selectedLocation?.status === 'VALID_MARINE' && !selectedLocation?.is_coastal) ||
    (selectedLocation?.name && selectedLocation.name.toLowerCase().includes('offshore')) ||
    (selectedLocation?.name && selectedLocation.name.toLowerCase().includes('waypoint'))
  );

  const cleanMapLocName = selectedLocation?.name
    ? (selectedLocation.name.replace(/\s*\([^)]*\)/g, '').trim() || selectedLocation.name)
    : 'Selected Operating Area';

  const centerCoordsFormatted = selectedLocation?.lat !== undefined && selectedLocation?.lon !== undefined
    ? `${Math.abs(selectedLocation.lat).toFixed(4)}° ${selectedLocation.lat >= 0 ? 'N' : 'S'}, ${Math.abs(selectedLocation.lon).toFixed(4)}° ${selectedLocation.lon >= 0 ? 'E' : 'W'}`
    : '17.6868° N, 83.2185° E';

  const domainClassificationTag = selectedLocation?.is_coastal
    ? 'COASTAL SECTOR'
    : isOffshoreDomain
    ? 'OFFSHORE SECTOR'
    : 'INLAND SECTOR';

  const activeConfig = mapLayers.find((l) => l.id === activeLayer) || mapLayers[0];

  // 1. Initialize Leaflet Map on Mount
  useEffect(() => {
    if (!mapContainerRef.current || mapInstanceRef.current) return;

    const initialLat = selectedLocation?.lat || 17.6868;
    const initialLon = selectedLocation?.lon || 83.2185;
    const initialZoom = isInland ? 11 : selectedLocation?.is_coastal ? 10 : 9.5;

    const map = L.map(mapContainerRef.current, {
      center: [initialLat, initialLon],
      zoom: initialZoom,
      zoomControl: false,
      attributionControl: false,
    });

    // Real Geographic Basemap: OpenStreetMap Standard (Unchanged)
    L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxZoom: 19,
      subdomains: 'abc',
      attribution: '&copy; OpenStreetMap contributors',
    }).addTo(map);

    // Overlay Layer Group for OCEANIS intelligence layers
    const overlayGroup = L.layerGroup().addTo(map);
    overlayLayerGroupRef.current = overlayGroup;

    // Custom Maritime Pulsing Beacon Marker
    const beaconIcon = L.divIcon({
      className: 'oceanis-custom-marker-wrapper',
      html: `
        <div class="oceanis-marker-beacon">
          <div class="beacon-pulse"></div>
          <div class="beacon-dot"></div>
          <div class="beacon-pin-badge">📍</div>
        </div>`,
      iconSize: [32, 32],
      iconAnchor: [16, 16],
    });

    const marker = L.marker([initialLat, initialLon], { icon: beaconIcon }).addTo(map);
    marker.bindPopup(
      `<div class="oceanis-map-popup">
        <strong class="popup-title">${cleanMapLocName}</strong>
        <span class="popup-coords">${centerCoordsFormatted}</span>
        <span class="popup-tag ${selectedLocation?.is_coastal ? 'tag-marine' : 'tag-inland'}">${domainClassificationTag}</span>
      </div>`,
      { closeButton: false, offset: [0, -12] }
    );
    markerRef.current = marker;

    // Map Click to select coordinates
    map.on('click', (e: L.LeafletMouseEvent) => {
      const lat = Number(e.latlng.lat.toFixed(4));
      const lon = Number(e.latlng.lng.toFixed(4));
      validateAndSetCoordinates(lat, lon, `Waypoint (${lat.toFixed(4)}, ${lon.toFixed(4)})`);
    });

    setTimeout(() => {
      map.invalidateSize();
    }, 100);

    mapInstanceRef.current = map;

    return () => {
      map.remove();
      mapInstanceRef.current = null;
    };
  }, []);

  // Invalidate map size on window resize
  useEffect(() => {
    const handleResize = () => {
      mapInstanceRef.current?.invalidateSize();
    };
    window.addEventListener('resize', handleResize);
    return () => window.removeEventListener('resize', handleResize);
  }, []);

  // 2. React to LocationContext changes: Smooth Auto-Centering and Marker Position
  useEffect(() => {
    const map = mapInstanceRef.current;
    if (!map || selectedLocation?.lat === undefined || selectedLocation?.lon === undefined) return;

    const targetLat = selectedLocation.lat;
    const targetLon = selectedLocation.lon;
    const targetZoom = isInland ? 11 : selectedLocation.is_coastal ? 10 : 9.5;

    map.flyTo([targetLat, targetLon], targetZoom, {
      duration: 0.8,
      easeLinearity: 0.25,
    });

    map.invalidateSize();

    if (markerRef.current) {
      markerRef.current.setLatLng([targetLat, targetLon]);
      markerRef.current.setPopupContent(
        `<div class="oceanis-map-popup">
          <strong class="popup-title">${cleanMapLocName}</strong>
          <span class="popup-coords">${centerCoordsFormatted}</span>
          <span class="popup-tag ${selectedLocation.is_coastal ? 'tag-marine' : 'tag-inland'}">${domainClassificationTag}</span>
        </div>`
      );
    }
  }, [selectedLocation?.lat, selectedLocation?.lon, selectedLocation?.name, isInland, domainClassificationTag, centerCoordsFormatted, cleanMapLocName]);

  // 3. Fetch & Render Real PostGIS + Dynamic Marine Intelligence GeoJSON Overlays
  useEffect(() => {
    const overlayGroup = overlayLayerGroupRef.current;
    if (!overlayGroup) return;

    overlayGroup.clearLayers();

    if (isInland) {
      setLayerMeta({
        layer: activeLayer,
        feature_count: 0,
        source: 'OCEANIS Inland Guard',
        data_type: 'INLAND_BLOCKED',
        freshness: 'UNAVAILABLE',
      });
      return;
    }

    const lat = selectedLocation?.lat ?? 17.6868;
    const lon = selectedLocation?.lon ?? 83.2185;
    let isCancelled = false;

    setIsLayerLoading(true);

    fetchMapLayerGeoJSON(activeLayer, lat, lon)
      .then((fc: GeoJSONFeatureCollection) => {
        if (isCancelled || !overlayLayerGroupRef.current) return;
        overlayLayerGroupRef.current.clearLayers();
        setLayerMeta(fc.metadata || null);

        if (!fc.features || fc.features.length === 0) {
          return;
        }

        const geoJsonLayer = L.geoJSON(fc as any, {
          style: (feature) => {
            const p = feature?.properties || {};
            if (activeLayer === 'fishing_zones') {
              const sClass = p.suitability_class || 'Moderate potential';
              if (sClass === 'High potential') {
                return { color: '#15803d', fillColor: '#22c55e', fillOpacity: 0.42, weight: 2.5 };
              }
              if (sClass === 'Moderate potential') {
                return { color: '#0284c7', fillColor: '#38bdf8', fillOpacity: 0.34, weight: 2 };
              }
              if (sClass === 'Low potential') {
                return { color: '#d97706', fillColor: '#f59e0b', fillOpacity: 0.28, weight: 2, dashArray: '4, 4' };
              }
              return { color: '#dc2626', fillColor: '#ef4444', fillOpacity: 0.32, weight: 2, dashArray: '6, 4' };
            }

            if (activeLayer === 'sst') {
              const isFront = p.zone_role === 'OUTER_SHELF_FRONT';
              return {
                color: isFront ? '#0369a1' : '#0284c7',
                fillColor: isFront ? '#0ea5e9' : '#38bdf8',
                fillOpacity: isFront ? 0.28 : 0.38,
                weight: 2,
              };
            }

            if (activeLayer === 'chlorophyll') {
              const isCore = p.zone_role === 'HIGH_BIOMASS_CORE';
              return {
                color: '#0d9488',
                fillColor: isCore ? '#10b981' : '#14b8a6',
                fillOpacity: isCore ? 0.38 : 0.26,
                weight: 2,
              };
            }

            if (activeLayer === 'waves') {
              const wh = Number(p.wave_height_m ?? p.value ?? 1.0);
              const waveColor = wh >= 2.5 ? '#e11d48' : wh >= 1.5 ? '#d97706' : '#0284c7';
              return { color: waveColor, weight: 4, opacity: 0.88, dashArray: '8, 6' };
            }

            if (activeLayer === 'wind') {
              const wspd = Number(p.wind_speed_kmh ?? p.value ?? 15.0);
              const windColor = wspd >= 40.0 ? '#e11d48' : wspd >= 25.0 ? '#d97706' : '#0ea5e9';
              return { color: windColor, weight: 3.5, opacity: 0.9 };
            }

            if (activeLayer === 'currents') {
              return { color: '#06b6d4', weight: 3.5, opacity: 0.9 };
            }

            if (activeLayer === 'hazard_zones') {
              const sev = (p.severity || p.safety_status || 'WARNING').toUpperCase();
              if (sev === 'CRITICAL' || sev === 'WARNING' || sev === 'BLOCKED') {
                return { color: '#e11d48', fillColor: '#f43f5e', fillOpacity: 0.36, weight: 2.5 };
              }
              if (sev === 'CAUTION') {
                return { color: '#d97706', fillColor: '#f59e0b', fillOpacity: 0.30, weight: 2, dashArray: '5, 4' };
              }
              return { color: '#059669', fillColor: '#10b981', fillOpacity: 0.22, weight: 2, dashArray: '5, 5' };
            }

            if (activeLayer === 'territorial_eez') {
              const bType = p.boundary_type || '';
              if (bType === 'TERRITORIAL_WATERS_12NM') {
                return { color: '#2563eb', weight: 2.5, dashArray: '6, 6' };
              }
              if (bType === 'CONTIGUOUS_ZONE_24NM') {
                return { color: '#0284c7', weight: 2, dashArray: '4, 6' };
              }
              if (bType === 'EEZ_200NM') {
                return { color: '#9333ea', weight: 2.5, dashArray: '10, 8' };
              }
              return { color: '#dc2626', fillColor: '#ef4444', fillOpacity: 0.28, weight: 2 };
            }

            if (activeLayer === 'protected_areas') {
              return { color: '#d97706', fillColor: '#f59e0b', fillOpacity: 0.32, weight: 2 };
            }

            if (activeLayer === 'bathymetry') {
              const depth = Number(p.depth_m || 50);
              const bColor = depth <= 20 ? '#38bdf8' : depth <= 50 ? '#0ea5e9' : depth <= 100 ? '#0284c7' : '#1e3a8a';
              return { color: bColor, weight: depth >= 100 ? 2.8 : 2, dashArray: depth >= 200 ? undefined : '5, 5' };
            }

            return { color: '#0284c7', weight: 2, fillOpacity: 0.3 };
          },

          pointToLayer: (feature, latlng) => {
            const p = feature?.properties || {};
            if (activeLayer === 'ports') {
              const isNearest = Boolean(p.is_nearest);
              return L.circleMarker(latlng, {
                radius: isNearest ? 9 : 7,
                color: isNearest ? '#15803d' : '#0369a1',
                fillColor: isNearest ? '#4ade80' : '#38bdf8',
                fillOpacity: 0.92,
                weight: 2.5,
              });
            }
            return L.circleMarker(latlng, {
              radius: 7,
              color: '#0284c7',
              fillColor: '#38bdf8',
              fillOpacity: 0.85,
              weight: 2,
            });
          },

          onEachFeature: (feature, layer) => {
            const p = feature?.properties || {};
            const tsText = formatTimestampShort(p.timestamp || p.observed_at || fc.metadata?.timestamp);
            const srcText = p.source || fc.metadata?.source || 'OCEANIS PostGIS';
            const dtypeText = p.data_type || fc.metadata?.data_type || 'OBSERVED';
            const freshText = p.freshness || fc.metadata?.freshness || 'FRESH';

            if (activeLayer === 'fishing_zones') {
              const scorePct = p.suitability_score !== undefined ? `${Math.round(Number(p.suitability_score) * 100)}%` : 'N/A';
              const sstTxt = p.sst_c !== null && p.sst_c !== undefined ? `${Number(p.sst_c).toFixed(1)}°C` : 'N/A';
              const chlTxt = p.chlorophyll_mg_m3 !== null && p.chlorophyll_mg_m3 !== undefined ? `${Number(p.chlorophyll_mg_m3).toFixed(2)} mg/m³` : 'N/A';
              const waveTxt = p.wave_height_m !== null && p.wave_height_m !== undefined ? `${Number(p.wave_height_m).toFixed(2)} m` : 'N/A';
              const windTxt = p.wind_speed_kmh !== null && p.wind_speed_kmh !== undefined ? `${Number(p.wind_speed_kmh).toFixed(1)} km/h` : 'N/A';

              layer.bindTooltip(
                `<div class="gis-overlay-tooltip">
                  <strong>${p.name || 'Fishing Potential Sector'}</strong><br/>
                  <span>Class: <strong>${p.suitability_class}</strong> (Suitability Index: ${scorePct})</span><br/>
                  <span>Safety: <strong>${p.safety_status}</strong> • Risk: ${p.risk_level} • Confidence: ${p.confidence}</span><br/>
                  <span>SST: ${sstTxt} • Chl-a: ${chlTxt} • Waves: ${waveTxt} • Wind: ${windTxt}</span><br/>
                  <span>Distance: ${p.distance_offshore_nm ?? '—'} NM • Shelf Depth: ~${p.depth_estimate_m ?? '—'}m</span><br/>
                  <small>Source: ${srcText} [${dtypeText} • ${freshText}] • ${tsText}</small><br/>
                  <small><em>${p.scientific_disclaimer || 'Suitability based on environmental telemetry; does not guarantee fish presence.'}</em></small>
                </div>`,
                { sticky: true }
              );
              return;
            }

            if (activeLayer === 'ports') {
              const distTxt = p.distance_nm !== null && p.distance_nm !== undefined
                ? `${p.distance_nm} NM (${p.distance_km} km)`
                : 'Reference Port';
              layer.bindPopup(
                `<div class="oceanis-map-popup">
                  <strong class="popup-title">${p.name} ${p.code ? `(${p.code})` : ''}</strong>
                  <span class="popup-coords">${p.port_type || 'Coastal Port'} • ${p.state || 'India'}</span>
                  <span class="popup-coords">Distance: <strong>${distTxt}</strong></span>
                  <span class="popup-tag tag-marine">${p.is_nearest ? 'NEAREST SAFE REFUGE' : 'POSTGIS PORT REGISTRY'}</span>
                </div>`,
                { closeButton: false, offset: [0, -8] }
              );
              layer.bindTooltip(
                `<div class="gis-overlay-tooltip">
                  <strong>${p.name} ${p.code ? `(${p.code})` : ''}</strong><br/>
                  <span>${p.port_type || 'Harbour'} • ${distTxt}</span><br/>
                  <small>Source: ${srcText}</small>
                </div>`,
                { sticky: true }
              );
              return;
            }

            if (activeLayer === 'hazard_zones') {
              const isWarn = (p.severity || '').toUpperCase() === 'WARNING' || (p.severity || '').toUpperCase() === 'CRITICAL';
              layer.bindTooltip(
                `<div class="gis-overlay-tooltip ${isWarn ? 'warning' : ''}">
                  <strong>${p.name || 'Marine Safety Advisory'}</strong><br/>
                  <span>Severity: <strong>${p.severity || p.safety_status || 'ADVISORY'}</strong> • Type: ${p.hazard_type || 'MARINE'}</span><br/>
                  <span>${p.description || ''}</span><br/>
                  <small>Source: ${srcText} [${dtypeText} • ${freshText}] • ${tsText}</small>
                </div>`,
                { sticky: true }
              );
              return;
            }

            if (activeLayer === 'protected_areas' || activeLayer === 'territorial_eez') {
              layer.bindTooltip(
                `<div class="gis-overlay-tooltip">
                  <strong>${p.name || 'Maritime Boundary / Zone'}</strong><br/>
                  <span>${p.description || p.jurisdiction || p.zone_type || ''}</span><br/>
                  ${p.authority ? `<span>Authority: ${p.authority}</span><br/>` : ''}
                  ${p.distance_nm !== undefined && p.distance_nm !== null ? `<span>Distance: ${p.distance_nm} NM (${p.distance_km} km)</span><br/>` : ''}
                  <small>Source: ${srcText} [${dtypeText}]</small>
                </div>`,
                { sticky: true }
              );
              return;
            }

            // Default tooltip for dynamic marine condition layers (sst, chlorophyll, waves, wind, currents, bathymetry)
            const extraDetail =
              p.thermal_regime ||
              p.water_colour_class ||
              p.sea_state ||
              p.wind_regime ||
              p.drift_regime ||
              p.shelf_zone ||
              '';
            layer.bindTooltip(
              `<div class="gis-overlay-tooltip">
                <strong>${p.name || activeConfig.label}</strong><br/>
                ${extraDetail ? `<span>${extraDetail}</span><br/>` : ''}
                <small>Source: ${srcText} [${dtypeText} • ${freshText}] • ${tsText}</small>
              </div>`,
              { sticky: true }
            );
          },
        });

        overlayLayerGroupRef.current.addLayer(geoJsonLayer);
      })
      .catch((err) => {
        console.error(`Failed to load GeoJSON map layer '${activeLayer}':`, err);
      })
      .finally(() => {
        if (!isCancelled) {
          setIsLayerLoading(false);
        }
      });

    return () => {
      isCancelled = true;
    };
  }, [activeLayer, selectedLocation?.lat, selectedLocation?.lon, isInland]);

  const handleZoomIn = () => mapInstanceRef.current?.zoomIn();
  const handleZoomOut = () => mapInstanceRef.current?.zoomOut();
  const handleReset = () => {
    if (selectedLocation?.lat && selectedLocation?.lon) {
      mapInstanceRef.current?.flyTo([selectedLocation.lat, selectedLocation.lon], selectedLocation.is_coastal ? 10 : 9.5);
    }
  };

  return (
    <div id="live-map" className={`live-ocean-map-card ocean-card ${isFullscreen ? 'fullscreen-map' : ''}`}>
      {/* 1. CLEAN MAP HEADER (Only shown if showHeader is true) */}
      {showHeader && (
        <div className="map-card-header">
          <div className="map-header-left">
            <h2 className="map-title-text">Live Ocean Intelligence Map</h2>
            <div className="map-meta-info-row">
              <span className="map-meta-item"><strong className="meta-lbl">{cleanMapLocName}</strong></span>
              <span className="map-meta-sep">•</span>
              <span className="map-meta-item">{centerCoordsFormatted}</span>
              <span className="map-meta-sep">•</span>
              <span className={`domain-badge ${isInland ? 'inland' : ''}`}>{domainClassificationTag}</span>
            </div>
          </div>

          <div className="map-header-actions">
            <button
              type="button"
              className="btn-map-fullscreen"
              onClick={() => setIsFullscreen(!isFullscreen)}
              title={isFullscreen ? 'Exit Full Screen' : 'Open in Full Screen'}
            >
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                {isFullscreen ? (
                  <path d="M8 3v3a2 2 0 0 1-2 2H3m18 0h-3a2 2 0 0 1-2-2V3m0 18v-3a2 2 0 0 1 2-2h3M3 16h3a2 2 0 0 1 2 2v3" />
                ) : (
                  <path d="M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7" />
                )}
              </svg>
              <span>{isFullscreen ? 'Exit' : 'Full Screen'}</span>
            </button>
          </div>
        </div>
      )}

      {/* 2. LAYER PILLS BAR */}
      <div className="map-layer-pills-bar">
        <span className="layer-pills-label">OVERLAYS:</span>
        <div className="layer-pills-scroll">
          {mapLayers.map((layer) => (
            <button
              key={layer.id}
              type="button"
              className={`layer-pill ${activeLayer === layer.id ? 'active' : ''}`}
              onClick={() => setActiveLayer(layer.id)}
              title={`Switch to ${layer.label}`}
            >
              <span className="layer-dot" />
              <span>{layer.label}</span>
            </button>
          ))}
        </div>
      </div>

      {/* 3. REAL GEOGRAPHIC MAP CONTAINER */}
      <div className="map-viewport-container" title="Click anywhere on the map to set waypoint coordinates">
        {/* Real Leaflet Map Container */}
        <div ref={mapContainerRef} className="leaflet-map-root" />

        {/* Loading Spinner during coordinate resolution */}
        {(isValidating || isLayerLoading) && (
          <div className="map-loading-overlay">
            <span className="map-loading-spinner" />
            <span>{isValidating ? 'Resolving spatial coordinates...' : 'Syncing PostGIS & telemetry layer...'}</span>
          </div>
        )}

        {/* Inland Location Protection Overlay */}
        {isInland && (
          <div className="inland-map-overlay-banner">
            <div className="inland-overlay-icon">🏞️</div>
            <div className="inland-overlay-body">
              <strong>INLAND LOCATION</strong>
              <span>Marine intelligence is unavailable for this location. Oceanographic and coastal models are inactive.</span>
            </div>
          </div>
        )}

        {/* Layer Legend & Provenance Overlay */}
        {!isInland && (
          <div className="map-legend-overlay">
            <div className="legend-header">
              <span className="legend-title">{activeConfig.legendTitle}</span>
              <span className="legend-unit">[{activeConfig.unit}]</span>
            </div>
            <div className="legend-gradient-bar">
              <div className={`gradient-fill gradient-${activeLayer}`} />
            </div>
            <div className="legend-scale-labels">
              {activeConfig.legendScale.map((label, idx) => (
                <span key={idx}>{label}</span>
              ))}
            </div>
            {layerMeta && (
              <div className="legend-provenance-meta" style={{ marginTop: '6px', fontSize: '10px', opacity: 0.85, borderTop: '1px solid rgba(148,163,184,0.25)', paddingTop: '4px' }}>
                <div><strong>Source:</strong> {layerMeta.source || 'PostGIS / OCEANIS'}</div>
                <div>
                  <strong>Type:</strong> {layerMeta.data_type || 'OBSERVED'} • <strong>Freshness:</strong> {layerMeta.freshness || 'FRESH'} • <strong>Features:</strong> {layerMeta.feature_count ?? 0}
                </div>
              </div>
            )}
          </div>
        )}

        {/* Map GIS Controls */}
        <div className="map-gis-controls">
          <button type="button" className="gis-ctrl-btn" onClick={handleZoomIn} title="Zoom In">+</button>
          <button type="button" className="gis-ctrl-btn" onClick={handleZoomOut} title="Zoom Out">−</button>
          <button type="button" className="gis-ctrl-btn" onClick={handleReset} title="Reset View">⊙</button>
          <button
            type="button"
            className="gis-ctrl-btn fs-btn"
            onClick={() => setIsFullscreen(!isFullscreen)}
            title={isFullscreen ? 'Exit Full Screen' : 'Full Screen'}
          >
            {isFullscreen ? '✕' : '⛶'}
          </button>
        </div>
      </div>
    </div>
  );
};

export default LiveOceanMap;
