import React, { useState, useMemo, useEffect, useRef } from 'react';
import { useLocationContext, isValidCoordinatePair } from '../../context/LocationContext';
import { LiveOceanMap } from '../../components/LiveOceanMap/LiveOceanMap';
import {
  searchLocations,
  fetchPortsGeoJSON,
  type LocationCandidate,
} from '../../services/api';
import './LiveMapPage.css';

interface SafePort {
  id: string;
  name: string;
  lat: number;
  lon: number;
  portType: string;
  state: string;
  berthStatus: 'Protected Harbor' | 'Available';
  distanceNm?: number;
}

function calcDistanceNm(lat1: number, lon1: number, lat2: number, lon2: number): number {
  const R = 6371; // km
  const dLat = ((lat2 - lat1) * Math.PI) / 180;
  const dLon = ((lon2 - lon1) * Math.PI) / 180;
  const a =
    Math.sin(dLat / 2) * Math.sin(dLat / 2) +
    Math.cos((lat1 * Math.PI) / 180) * Math.cos((lat2 * Math.PI) / 180) * Math.sin(dLon / 2) * Math.sin(dLon / 2);
  const c = 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
  const distKm = R * c;
  return Number((distKm * 0.539957).toFixed(1));
}

function calcBearing(lat1: number, lon1: number, lat2: number, lon2: number): string {
  const y = Math.sin(((lon2 - lon1) * Math.PI) / 180) * Math.cos((lat2 * Math.PI) / 180);
  const x =
    Math.cos((lat1 * Math.PI) / 180) * Math.sin((lat2 * Math.PI) / 180) -
    Math.sin((lat1 * Math.PI) / 180) * Math.cos((lat2 * Math.PI) / 180) * Math.cos(((lon2 - lon1) * Math.PI) / 180);
  let brng = (Math.atan2(y, x) * 180) / Math.PI;
  brng = (brng + 360) % 360;

  const cardinalDirections = [
    'N', 'NNE', 'NE', 'ENE', 'E', 'ESE', 'SE', 'SSE',
    'S', 'SSW', 'SW', 'WSW', 'W', 'WNW', 'NW', 'NNW',
  ];
  const index = Math.round(brng / 22.5) % 16;
  return `${Math.round(brng)}° ${cardinalDirections[index]}`;
}

export const LiveMapPage: React.FC = () => {
  const {
    selectedLocation,
    validateAndSetQuery,
    validateAndSetCoordinates,
    useCurrentLocation: requestCurrentLocation,
    isValidating,
    setIsChangeModalOpen,
  } = useLocationContext();

  const [selectedPort, setSelectedPort] = useState<string>('');
  const [activeTab, setActiveTab] = useState<'layers' | 'ports' | 'vessels'>('layers');
  const [backendPorts, setBackendPorts] = useState<SafePort[]>([]);
  const [isLoadingPorts, setIsLoadingPorts] = useState<boolean>(false);

  // Search state
  const [searchQuery, setSearchQuery] = useState<string>('');
  const [suggestions, setSuggestions] = useState<LocationCandidate[]>([]);
  const [isDropdownOpen, setIsDropdownOpen] = useState<boolean>(false);
  const [isSearching, setIsSearching] = useState<boolean>(false);
  const searchContainerRef = useRef<HTMLDivElement>(null);

  const hasValidCoords =
    selectedLocation.status !== 'UNRESOLVED' &&
    isValidCoordinatePair(selectedLocation.lat, selectedLocation.lon);
  const activeLat = hasValidCoords ? (selectedLocation.lat as number) : undefined;
  const activeLon = hasValidCoords ? (selectedLocation.lon as number) : undefined;
  const isUnresolved = !hasValidCoords;

  // Close dropdown on outside click
  useEffect(() => {
    function handleClickOutside(event: MouseEvent) {
      if (searchContainerRef.current && !searchContainerRef.current.contains(event.target as Node)) {
        setIsDropdownOpen(false);
      }
    }
    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, []);

  // Load real coastal ports from PostGIS backend (/api/v1/geospatial/ports?format=geojson)
  // Only query when a valid coordinate pair is available (never query undefined or Null Island).
  useEffect(() => {
    let isMounted = true;
    if (!hasValidCoords || activeLat === undefined || activeLon === undefined) {
      setBackendPorts([]);
      setSelectedPort('');
      setIsLoadingPorts(false);
      return;
    }

    setIsLoadingPorts(true);
    fetchPortsGeoJSON(activeLat, activeLon)
      .then((fc) => {
        if (!isMounted) return;
        const loaded: SafePort[] = [];
        for (let idx = 0; idx < (fc.features || []).length; idx++) {
          const feat = fc.features[idx];
          const coords = feat.geometry?.coordinates;
          if (!Array.isArray(coords) || coords.length < 2) continue;
          const lon = Number(coords[0]);
          const lat = Number(coords[1]);
          if (!isValidCoordinatePair(lat, lon)) continue;
          const p = feat.properties || {};
          const pType = String(p.port_type || 'PORT');
          loaded.push({
            id: String(feat.id || p.id || `port-${idx}`),
            name: p.name || `Coastal Port ${idx + 1}`,
            lat,
            lon,
            portType: pType,
            state: p.state || p.country || 'India',
            berthStatus: pType.includes('MAJOR') ? 'Protected Harbor' : 'Available',
            distanceNm: p.distance_nautical_miles ?? undefined,
          });
        }
        setBackendPorts(loaded);
      })
      .catch((err) => {
        console.warn('Error loading PostGIS ports for LiveMapPage:', err);
      })
      .finally(() => {
        if (isMounted) setIsLoadingPorts(false);
      });

    return () => {
      isMounted = false;
    };
  }, [hasValidCoords, activeLat, activeLon]);

  // Fetch location suggestions with debounce
  useEffect(() => {
    if (!searchQuery.trim() || searchQuery.trim().length < 2) {
      setSuggestions([]);
      return;
    }

    const timer = setTimeout(async () => {
      setIsSearching(true);
      try {
        const res = await searchLocations(searchQuery.trim(), 8);
        setSuggestions(res.results || []);
        setIsDropdownOpen(true);
      } catch (err) {
        console.error('Error fetching location suggestions:', err);
      } finally {
        setIsSearching(false);
      }
    }, 250);

    return () => clearTimeout(timer);
  }, [searchQuery]);

  const handleSelectCandidate = async (candidate: LocationCandidate) => {
    setIsDropdownOpen(false);
    setSearchQuery(candidate.name);
    await validateAndSetCoordinates(candidate.latitude, candidate.longitude, candidate.name);
  };

  const handleSearchSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!searchQuery.trim()) return;

    setIsDropdownOpen(false);

    // Check if input is "latitude, longitude"
    const coordMatch = searchQuery.match(/^(-?\d+(?:\.\d+)?)[,\s]+(-?\d+(?:\.\d+)?)$/);
    if (coordMatch) {
      const lat = parseFloat(coordMatch[1]);
      const lon = parseFloat(coordMatch[2]);
      if (!isNaN(lat) && !isNaN(lon) && lat >= -90 && lat <= 90 && lon >= -180 && lon <= 180) {
        await validateAndSetCoordinates(lat, lon, `Waypoint (${lat.toFixed(4)}, ${lon.toFixed(4)})`);
        return;
      }
    }

    await validateAndSetQuery(searchQuery.trim());
  };

  const safePorts = useMemo(() => {
    if (!hasValidCoords || activeLat === undefined || activeLon === undefined) {
      return [];
    }
    return backendPorts
      .map((p) => {
        const dist = p.distanceNm ?? calcDistanceNm(activeLat, activeLon, p.lat, p.lon);
        const bearing = calcBearing(activeLat, activeLon, p.lat, p.lon);
        return {
          ...p,
          distanceNm: dist,
          bearing,
          coordinates: `${Math.abs(p.lat).toFixed(4)}° ${p.lat >= 0 ? 'N' : 'S'}, ${Math.abs(p.lon).toFixed(4)}° ${p.lon >= 0 ? 'E' : 'W'}`,
        };
      })
      .sort((a, b) => a.distanceNm - b.distanceNm);
  }, [backendPorts, hasValidCoords, activeLat, activeLon]);

  useEffect(() => {
    if (safePorts.length > 0 && (!selectedPort || !safePorts.some((r) => r.id === selectedPort))) {
      setSelectedPort(safePorts[0].id);
    } else if (safePorts.length === 0 && selectedPort) {
      setSelectedPort('');
    }
  }, [safePorts, selectedPort]);

  const nearestRefuge = safePorts[0];

  // Derive coastal status tag without treating UNRESOLVED as INLAND
  const isInland =
    !isUnresolved &&
    (selectedLocation.status === 'INLAND' ||
      (selectedLocation.is_coastal === false && selectedLocation.is_marine === false));
  const isOffshore =
    !isUnresolved &&
    !isInland &&
    Boolean(selectedLocation.is_coastal || selectedLocation.is_marine) &&
    (selectedLocation.distance_to_coast_km ?? 0) > 20.0;
  const coastalStatusTag = isUnresolved ? 'UNRESOLVED' : isInland ? 'INLAND' : isOffshore ? 'OFFSHORE' : 'COASTAL';

  return (
    <div className="live-map-page-container">
      {/* Top Banner with Active Dynamic Location Context & Search */}
      <div className="gis-top-banner">
        <div className="gis-banner-header-row">
          <div className="gis-banner-left">
            <div className="gis-pulse-indicator">
              <span className="pulse-dot" />
              <span className="pulse-label">LIVE GIS SPATIAL ENGINE</span>
            </div>
            <h1 className="gis-main-heading">Geospatial Intelligence & Navigation Map</h1>
            <p className="gis-subheading">
              {isUnresolved ? (
                <>No location selected. Search for a coastal port, enter coordinates, or use GPS to load live spatial layers.</>
              ) : (
                <>
                  Active Spatial Context: <strong>{selectedLocation.name}</strong> ({selectedLocation.coordinates}) • {selectedLocation.state || selectedLocation.region}
                </>
              )}
            </p>
          </div>

          {/* Integrated Location Search Toolbar */}
          <div className="gis-search-toolbar" ref={searchContainerRef}>
            <form onSubmit={handleSearchSubmit} className="gis-search-form">
              <div className="gis-search-input-wrapper">
                <svg className="gis-search-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                  <circle cx="11" cy="11" r="8" />
                  <line x1="21" y1="21" x2="16.65" y2="16.65" />
                </svg>
                <input
                  type="text"
                  className="gis-search-input"
                  placeholder="Search port, waypoint or coordinates (e.g. Paradip, 15.2, 80.5)..."
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  onFocus={() => {
                    if (suggestions.length > 0) setIsDropdownOpen(true);
                  }}
                  autoComplete="off"
                />
                {searchQuery && (
                  <button
                    type="button"
                    className="gis-search-clear-btn"
                    onClick={() => {
                      setSearchQuery('');
                      setSuggestions([]);
                      setIsDropdownOpen(false);
                    }}
                    aria-label="Clear search input"
                  >
                    ✕
                  </button>
                )}
                <button type="submit" className="gis-search-submit-btn" disabled={isValidating}>
                  {isValidating ? 'Resolving...' : 'Locate'}
                </button>
              </div>
            </form>

            <button
              type="button"
              className="gis-gps-btn"
              onClick={() => requestCurrentLocation()}
              disabled={isValidating}
              title="Detect GPS / Current Location"
            >
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                <polygon points="3 11 22 2 13 21 11 13 3 11" />
              </svg>
              <span>GPS</span>
            </button>

            <button
              type="button"
              className="gis-modal-btn"
              onClick={() => setIsChangeModalOpen(true)}
              title="Open Location Directory Modal"
            >
              <span>Change</span>
            </button>

            {/* Suggestions Dropdown */}
            {isDropdownOpen && (
              <div className="gis-search-dropdown">
                {isSearching ? (
                  <div className="gis-dropdown-msg">Searching coastal ports & maritime waypoints...</div>
                ) : suggestions.length > 0 ? (
                  suggestions.map((s) => (
                    <button
                      key={s.id || `${s.latitude}-${s.longitude}`}
                      type="button"
                      className={`gis-dropdown-item ${s.is_coastal ? 'is-coastal' : 'is-inland'}`}
                      onClick={() => handleSelectCandidate(s)}
                    >
                      <span className="gis-dropdown-icon">{s.is_coastal ? '⚓' : '📍'}</span>
                      <div className="gis-dropdown-info">
                        <div className="gis-dropdown-line1">
                          <strong>{s.name}</strong>
                          <span className={`gis-status-badge ${s.is_coastal ? 'badge-coastal' : 'badge-inland'}`}>
                            {s.is_coastal ? 'Coastal' : 'Inland'}
                          </span>
                        </div>
                        <span className="gis-dropdown-sub">{s.display_name} • {s.distance_to_coast_km} km to coast</span>
                      </div>
                    </button>
                  ))
                ) : (
                  <div className="gis-dropdown-msg">No matching locations found. Press enter to search or input coordinates (lat, lon).</div>
                )}
              </div>
            )}
          </div>
        </div>

        {/* Clean Metadata Cards Grid */}
        <div className="gis-meta-cards-grid">
          <div className="gis-meta-card primary">
            <span className="gis-meta-label">ACTIVE SPATIAL CONTEXT</span>
            <span className="gis-meta-value main-title">
              {isUnresolved ? 'Location Not Selected' : selectedLocation.name}
            </span>
            <span className="gis-meta-sub">
              {isUnresolved ? 'Select a coastal or offshore point' : selectedLocation.coordinates}
            </span>
          </div>

          <div className="gis-meta-card">
            <span className="gis-meta-label">COASTAL STATUS</span>
            <div className="gis-meta-badge-row">
              <span className={`gis-coastal-tag tag-${coastalStatusTag.toLowerCase()}`}>
                {coastalStatusTag}
              </span>
            </div>
            <span className="gis-meta-sub">
              {isUnresolved ? 'Awaiting location selection' : selectedLocation.marine_context || 'Maritime Sector'}
            </span>
          </div>

          <div className="gis-meta-card">
            <span className="gis-meta-label">BOUNDS</span>
            <span className="gis-meta-value">PostGIS EPSG:4326</span>
            <span className="gis-meta-sub">WGS 84 Dynamic Grid</span>
          </div>

          <div className="gis-meta-card">
            <span className="gis-meta-label">NEAREST REFUGE</span>
            <span className="gis-meta-value port-title">
              {isUnresolved
                ? 'Select location'
                : nearestRefuge
                ? nearestRefuge.name
                : isLoadingPorts
                ? 'Loading PostGIS...'
                : 'Unavailable'}
            </span>
            <span className="gis-meta-sub">
              {nearestRefuge ? `${nearestRefuge.distanceNm} NM • Bearing ${nearestRefuge.bearing}` : 'N/A'}
            </span>
          </div>

          <div className="gis-meta-card">
            <span className="gis-meta-label">STATUS</span>
            <div className="gis-status-live-pill">
              <span className="status-live-dot" />
              <span className="gis-meta-value status-active">
                {isUnresolved ? 'AWAITING LOCATION' : 'REAL-TIME SYNC'}
              </span>
            </div>
            <span className="gis-meta-sub">PostGIS Spatial Engine</span>
          </div>
        </div>

        {/* Unresolved Location Guidance Banner */}
        {isUnresolved && (
          <div className="gis-inland-alert-banner">
            <span className="inland-alert-icon">📍</span>
            <div className="inland-alert-body">
              <strong>Location Required for Live Spatial Layers</strong>
              <p>
                No coordinates are currently selected. Use the search bar above, click GPS, or choose a coastal/offshore location to load PostGIS ports and marine map overlays.
              </p>
            </div>
          </div>
        )}

        {/* Inland Protection Banner */}
        {isInland && (
          <div className="gis-inland-alert-banner">
            <span className="inland-alert-icon">⚠️</span>
            <div className="inland-alert-body">
              <strong>Inland Coordinates Detected ({selectedLocation.name} — {selectedLocation.coordinates})</strong>
              <p>
                Distance to coast is {selectedLocation.distance_to_coast_km ?? '50+'} km. Oceanographic wave fields, SST radiometry, and marine operational models are protected and blocked for inland coordinates. Please search for a coastal port or click an offshore point on the map.
              </p>
            </div>
          </div>
        )}
      </div>

      {/* Main Interactive Map Layout */}
      <div className="gis-workspace-grid">
        <div className="gis-map-viewport-wrapper">
          {hasValidCoords ? (
            <LiveOceanMap />
          ) : (
            <div className="gis-inland-alert-banner" style={{ margin: '1.5rem' }}>
              <span className="inland-alert-icon">🗺️</span>
              <div className="inland-alert-body">
                <strong>Select a Location to Display Live Ocean Map</strong>
                <p>
                  Map layers and marine telemetry remain paused until valid coordinates are chosen. Search above, use GPS, or open the location directory.
                </p>
                <button
                  type="button"
                  className="gis-modal-btn"
                  style={{ marginTop: '0.75rem' }}
                  onClick={() => setIsChangeModalOpen(true)}
                >
                  Choose Location
                </button>
              </div>
            </div>
          )}
        </div>

        <div className="gis-sidebar-panel">
          <div className="gis-panel-tabs">
            <button
              type="button"
              className={`gis-tab-btn ${activeTab === 'layers' ? 'active' : ''}`}
              onClick={() => setActiveTab('layers')}
            >
              Active Feeds
            </button>
            <button
              type="button"
              className={`gis-tab-btn ${activeTab === 'ports' ? 'active' : ''}`}
              onClick={() => setActiveTab('ports')}
            >
              Refuge Ports ({safePorts.length})
            </button>
            <button
              type="button"
              className={`gis-tab-btn ${activeTab === 'vessels' ? 'active' : ''}`}
              onClick={() => setActiveTab('vessels')}
            >
              Vessel Traffic
            </button>
          </div>

          <div className="gis-tab-content">
            {activeTab === 'layers' && (
              <div className="gis-layers-info">
                <div className="gis-card-header">
                  <h3>Backend GeoJSON Spatial Layers</h3>
                  <span className="badge-count">11 Layers</span>
                </div>
                <div className="layer-item-list">
                  <div className="layer-item">
                    <span className="layer-dot" style={{ background: '#16a34a' }} />
                    <div className="layer-info">
                      <strong>Dynamic Fishing Suitability Zones</strong>
                      <p>Condition-driven offshore zones via FishingReasoningEngine</p>
                    </div>
                    <span className="layer-source">Backend</span>
                  </div>
                  <div className="layer-item">
                    <span className="layer-dot" style={{ background: '#0284c7' }} />
                    <div className="layer-info">
                      <strong>Sea Surface Temperature & Chlorophyll-a</strong>
                      <p>Live coastal telemetry contours</p>
                    </div>
                    <span className="layer-source">Copernicus</span>
                  </div>
                  <div className="layer-item">
                    <span className="layer-dot" style={{ background: '#e11d48' }} />
                    <div className="layer-info">
                      <strong>Hazard Zones & Cyclone Tracks</strong>
                      <p>PostGIS hazard polygons & active storm vectors</p>
                    </div>
                    <span className="layer-source">PostGIS</span>
                  </div>
                  <div className="layer-item">
                    <span className="layer-dot" style={{ background: '#9333ea' }} />
                    <div className="layer-info">
                      <strong>12 NM Territorial & 200 NM EEZ</strong>
                      <p>PostGIS maritime boundary lines + Restricted & Protected zones</p>
                    </div>
                    <span className="layer-source">PostGIS</span>
                  </div>
                  <div className="layer-item">
                    <span className="layer-dot" style={{ background: '#d97706' }} />
                    <div className="layer-info">
                      <strong>Continental Shelf Contours</strong>
                      <p>Distance-from-coast shelf break reference lines</p>
                    </div>
                    <span className="layer-source">PostGIS</span>
                  </div>
                </div>
              </div>
            )}

            {activeTab === 'ports' && (
              <div className="gis-ports-directory">
                <div className="gis-card-header">
                  <h3>PostGIS Designated Safe Port Havens</h3>
                  <span className="badge-count">{safePorts.length} Ports</span>
                </div>
                <p className="gis-ports-subtitle">
                  {isUnresolved
                    ? 'Select a valid coastal or offshore location to view nearby PostGIS refuge ports.'
                    : `Real coastal ports from PostGIS ranked by nautical distance from ${selectedLocation.name}.`}
                </p>
                <div className="safe-ports-list">
                  {safePorts.map((port) => (
                    <div
                      key={port.id}
                      className={`port-item-card ${selectedPort === port.id ? 'selected' : ''}`}
                      onClick={() => {
                        setSelectedPort(port.id);
                        validateAndSetCoordinates(port.lat, port.lon, port.name);
                      }}
                      title="Click to set active map location to this port"
                    >
                      <div className="port-header">
                        <strong className="port-name">{port.name}</strong>
                        <span className={`port-status-badge status-${port.berthStatus.toLowerCase().replace(/\s+/g, '-')}`}>
                          {port.portType.replace(/_/g, ' ')}
                        </span>
                      </div>
                      <div className="port-meta-grid">
                        <div className="port-metric">
                          <span className="metric-label">Distance:</span>
                          <span className="metric-val">{port.distanceNm} NM</span>
                        </div>
                        <div className="port-metric">
                          <span className="metric-label">Bearing:</span>
                          <span className="metric-val">{port.bearing}</span>
                        </div>
                        <div className="port-metric">
                          <span className="metric-label">State:</span>
                          <span className="metric-val">{port.state}</span>
                        </div>
                        <div className="port-metric">
                          <span className="metric-label">Coords:</span>
                          <span className="metric-val">{port.coordinates}</span>
                        </div>
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {activeTab === 'vessels' && (
              <div className="gis-vessel-traffic">
                <div className="gis-card-header">
                  <h3>AIS Vessel Traffic Feed</h3>
                  <span className="badge-count">UNAVAILABLE</span>
                </div>
                <div className="vessel-notices">
                  <div className="vessel-notice-card warning">
                    <span className="notice-icon">ℹ️</span>
                    <div className="notice-body">
                      <strong>Live AIS Transponder Stream Unavailable</strong>
                      <p>
                        No real-time terrestrial or satellite AIS transponder feed is connected to the backend. OCEANIS does not display fabricated vessel counts. Use the Marine Operations workspace to evaluate planned vessel transit routes.
                      </p>
                    </div>
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};

export default LiveMapPage;
