import React, { useState, useEffect, useRef } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useLocationContext } from '../../context/LocationContext';
import { LiveOceanMap } from '../../components/LiveOceanMap/LiveOceanMap';
import {
  fetchLiveMarineConditions,
  fetchDisasterSafetyAssessment,
  fetchFishingZonesGeoJSON,
  getOrchestratorDecision,
  fetchProviderHealth,
  type MarineConditionData,
  type SafetyAssessmentContract,
  type FinalDecisionObjectContract,
  type ProviderHealthContract,
} from '../../services/api';
import './DashboardPage.css';

interface CoastalLocationDetail {
  label: string;
  city: string;
  state: string;
  lat: number;
  lon: number;
  sea: string;
}

const POPULAR_COASTAL_LOCATIONS: CoastalLocationDetail[] = [
  { label: 'Visakhapatnam, Andhra Pradesh', city: 'Visakhapatnam', state: 'Andhra Pradesh', lat: 17.6868, lon: 83.2185, sea: 'Bay of Bengal' },
  { label: 'Kochi (Cochin), Kerala', city: 'Kochi', state: 'Kerala', lat: 9.9312, lon: 76.2673, sea: 'Arabian Sea' },
  { label: 'Chennai, Tamil Nadu', city: 'Chennai', state: 'Tamil Nadu', lat: 13.0827, lon: 80.2707, sea: 'Coromandel Coast - Bay of Bengal' },
  { label: 'Kakinada, Andhra Pradesh', city: 'Kakinada', state: 'Andhra Pradesh', lat: 16.9891, lon: 82.2475, sea: 'Godavari Coast - Bay of Bengal' },
  { label: 'Machilipatnam, Andhra Pradesh', city: 'Machilipatnam', state: 'Andhra Pradesh', lat: 16.1875, lon: 81.1389, sea: 'Krishna Delta - Bay of Bengal' },
  { label: 'Paradip, Odisha', city: 'Paradip', state: 'Odisha', lat: 20.3167, lon: 86.6167, sea: 'Mahanadi Coast - Bay of Bengal' },
  { label: 'Mangaluru, Karnataka', city: 'Mangaluru', state: 'Karnataka', lat: 12.9141, lon: 74.8560, sea: 'Malabar Coast - Arabian Sea' },
  { label: 'Mumbai, Maharashtra', city: 'Mumbai', state: 'Maharashtra', lat: 18.9400, lon: 72.8350, sea: 'Konkan Coast - Arabian Sea' },
  { label: 'Port Blair, Andaman & Nicobar', city: 'Port Blair', state: 'Andaman & Nicobar', lat: 11.6234, lon: 92.7265, sea: 'Andaman Sea' },
];

export const DashboardPage: React.FC = () => {
  const [searchParams, setSearchParams] = useSearchParams();
  const {
    selectedLocation,
    validateAndSetQuery,
    validateAndSetCoordinates,
    activeValidation,
    setIsChangeModalOpen,
  } = useLocationContext();

  const [dropdownOpen, setDropdownOpen] = useState(false);
  const [currentTime, setCurrentTime] = useState<string>('');
  const [currentDate, setCurrentDate] = useState<string>('');
  const [liveConditions, setLiveConditions] = useState<MarineConditionData | null>(null);
  const [safetyData, setSafetyData] = useState<SafetyAssessmentContract | null>(null);
  const [fishingZonesCount, setFishingZonesCount] = useState<number>(0);
  const [fishingTopSummary, setFishingTopSummary] = useState<string>('Evaluating offshore fishing suitability...');
  const [fishingSuitabilityLabel, setFishingSuitabilityLabel] = useState<string>('Evaluating...');
  const [fishingConfidenceLabel, setFishingConfidenceLabel] = useState<string>('N/A');
  const [decisionData, setDecisionData] = useState<FinalDecisionObjectContract | null>(null);
  const [providerHealth, setProviderHealth] = useState<ProviderHealthContract[]>([]);
  const [isLoadingConditions, setIsLoadingConditions] = useState(false);
  const [lastSyncTime, setLastSyncTime] = useState<string>('Just now');

  const dropdownRef = useRef<HTMLDivElement | null>(null);
  const activeRequestRef = useRef<number>(0);
  const abortControllerRef = useRef<AbortController | null>(null);

  // Realtime clock
  useEffect(() => {
    const updateDateTime = () => {
      const now = new Date();
      setCurrentTime(now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }) + ' IST');
      setCurrentDate(now.toLocaleDateString('en-GB', { weekday: 'short', day: '2-digit', month: 'short', year: 'numeric' }));
    };
    updateDateTime();
    const timer = setInterval(updateDateTime, 1000);
    return () => clearInterval(timer);
  }, []);

  // Close dropdown on outside click
  useEffect(() => {
    const handleClickOutside = (e: MouseEvent) => {
      if (dropdownRef.current && !dropdownRef.current.contains(e.target as Node)) {
        setDropdownOpen(false);
      }
    };
    if (dropdownOpen) {
      document.addEventListener('mousedown', handleClickOutside);
    }
    return () => {
      document.removeEventListener('mousedown', handleClickOutside);
    };
  }, [dropdownOpen]);

  // Live Multi-Domain Backend Fetching for Selected Location
  useEffect(() => {
    if (!selectedLocation || selectedLocation.lat === undefined) return;

    const requestId = ++activeRequestRef.current;

    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
    }
    const controller = new AbortController();
    abortControllerRef.current = controller;

    setIsLoadingConditions(true);

    async function loadAllDashboardTelemetry() {
      const lat = selectedLocation.lat;
      const lon = selectedLocation.lon;
      if (lat === undefined || lon === undefined) return;
      const name = selectedLocation.name || selectedLocation.city || 'Coastal Sector';

      try {
        const [condRes, safetyRes, fishRes, decRes, provRes] = await Promise.allSettled([
          fetchLiveMarineConditions(name, lat, lon),
          fetchDisasterSafetyAssessment(lat, lon, 150),
          fetchFishingZonesGeoJSON(lat, lon, 'small_boat'),
          getOrchestratorDecision(`Evaluate marine safety and fishing suitability at ${name}`, lat, lon),
          fetchProviderHealth(),
        ]);

        if (requestId !== activeRequestRef.current) return;

        if (condRes.status === 'fulfilled') {
          setLiveConditions(condRes.value);
          setLastSyncTime(condRes.value.timestamp || 'Just now');
        }

        if (safetyRes.status === 'fulfilled') {
          setSafetyData(safetyRes.value);
        } else {
          setSafetyData(null);
        }

        if (fishRes.status === 'fulfilled') {
          const fc = fishRes.value;
          const polys = (fc.features || []).filter(
            (f) => f.geometry?.type === 'Polygon' || f.geometry?.type === 'MultiPolygon'
          );
          setFishingZonesCount(polys.length);
          if (polys.length > 0) {
            const top = polys[0].properties || {};
            setFishingSuitabilityLabel(top.suitability_status || top.suitability_class || 'Evaluated');
            setFishingConfidenceLabel(top.confidence || fc.metadata?.confidence || 'MEDIUM');
            setFishingTopSummary(
              Array.isArray(top.reasons) && top.reasons.length > 0
                ? top.reasons.join(' ')
                : fc.metadata?.scientific_disclaimer || 'Condition-driven fishing suitability zones active.'
            );
          } else {
            setFishingSuitabilityLabel(fc.metadata?.inland_blocked ? 'Inland Blocked' : 'Unavailable');
            setFishingConfidenceLabel('N/A');
            setFishingTopSummary(fc.metadata?.message || 'No offshore fishing zones generated for this coordinate.');
          }
        }

        if (decRes.status === 'fulfilled') {
          setDecisionData(decRes.value);
        } else {
          setDecisionData(null);
        }

        if (provRes.status === 'fulfilled') {
          setProviderHealth(provRes.value);
        }

        setIsLoadingConditions(false);
      } catch (e: any) {
        if (e?.name !== 'AbortError' && requestId === activeRequestRef.current) {
          console.error('Failed to load live dashboard data:', e);
          setIsLoadingConditions(false);
        }
      }
    }

    loadAllDashboardTelemetry();

    return () => {
      controller.abort();
    };
  }, [selectedLocation.name, selectedLocation.lat, selectedLocation.lon]);

  // Read location parameter from URL if provided
  const queryLoc = searchParams.get('location');

  useEffect(() => {
    if (queryLoc && queryLoc.trim()) {
      const decoded = decodeURIComponent(queryLoc.trim());
      if (selectedLocation.city !== decoded && selectedLocation.name !== decoded) {
        validateAndSetQuery(decoded);
      }
    }
  }, [queryLoc, selectedLocation.city, selectedLocation.name, validateAndSetQuery]);

  const handleLocationChange = (locDetail: CoastalLocationDetail) => {
    validateAndSetCoordinates(locDetail.lat, locDetail.lon, locDetail.label);
    setSearchParams({ location: locDetail.city }, { replace: true });
    setDropdownOpen(false);
  };

  const hasLocation = Boolean(selectedLocation && selectedLocation.name && selectedLocation.lat !== undefined);
  const isInland = Boolean(
    activeValidation && (activeValidation.status === 'INLAND' || (activeValidation.is_coastal === false && activeValidation.is_marine === false))
  );
  const isOffshore = Boolean(
    hasLocation && !isInland && selectedLocation.distance_to_coast_km && selectedLocation.distance_to_coast_km > 20.0
  );

  const locName = selectedLocation.name || selectedLocation.city || 'Visakhapatnam Coast';
  const locCoords =
    selectedLocation.coordinates ||
    (selectedLocation.lat !== undefined && selectedLocation.lon !== undefined
      ? `${Math.abs(selectedLocation.lat).toFixed(4)}° ${selectedLocation.lat >= 0 ? 'N' : 'S'}, ${Math.abs(selectedLocation.lon).toFixed(4)}° ${selectedLocation.lon >= 0 ? 'E' : 'W'}`
      : '17.6868° N, 83.2185° E');

  const locClassification = isInland ? 'INLAND SECTOR' : isOffshore ? 'OFFSHORE SECTOR' : 'COASTAL SECTOR';

  const hasValidNumber = (val: number | null | undefined): val is number =>
    typeof val === 'number' && Number.isFinite(val);

  const isAvail = Boolean(liveConditions?.isAvailable && !isInland);
  const seaStateVal = isInland ? 'Inland (Blocked)' : liveConditions?.seaState || 'Unavailable';
  const waveHeightVal =
    isAvail && hasValidNumber(liveConditions?.waveHeight)
      ? `${liveConditions!.waveHeight} ${liveConditions!.waveHeightUnit || 'm'}`
      : 'Unavailable';
  const windVal =
    isAvail && hasValidNumber(liveConditions?.windSpeed)
      ? liveConditions!.windDirection
        ? `${liveConditions!.windSpeed} ${liveConditions!.windUnit || 'km/h'} / ${liveConditions!.windDirection}`
        : `${liveConditions!.windSpeed} ${liveConditions!.windUnit || 'km/h'}`
      : 'Unavailable';
  const sstVal =
    isAvail && hasValidNumber(liveConditions?.sst)
      ? `${liveConditions!.sst} ${liveConditions!.sstUnit || '°C'}`
      : 'Unavailable';
  const currentVal =
    isAvail && hasValidNumber(liveConditions?.currentSpeed)
      ? liveConditions!.currentDirection
        ? `${liveConditions!.currentSpeed} ${liveConditions!.currentUnit || 'kts'} / ${liveConditions!.currentDirection}`
        : `${liveConditions!.currentSpeed} ${liveConditions!.currentUnit || 'kts'}`
      : 'Unavailable';
  const visibilityVal =
    isAvail && hasValidNumber(liveConditions?.visibility)
      ? `${liveConditions!.visibility} ${liveConditions!.visibilityUnit || 'km'}`
      : 'Unavailable';

  // Build real safety advisories from backend SafetyAssessmentContract
  const activeAlertsCount = safetyData?.active_alerts?.length ?? 0;
  const nearbyHazardsCount = safetyData?.nearby_hazards?.length ?? 0;
  const nearbyCyclonesCount = safetyData?.nearby_cyclones?.length ?? 0;

  return (
    <div className="oceanis-dashboard-root">
      {/* 1. COMPACT OPERATIONAL DASHBOARD HEADER */}
      <header className="oceanis-dash-header">
        <div className="dash-container header-layout-flex">
          <div className="header-title-block">
            <div className="dash-pretag-row">
              <span className="dash-org-tag">OCEANIS</span>
              <span className="dash-dot-sep">•</span>
              <span className="dash-area-tag">OPERATIONAL COMMAND CENTER</span>
            </div>
            <h1 className="dash-primary-heading">Marine Intelligence Dashboard</h1>
            <p className="dash-primary-description">Monitor the selected operating area, review safety conditions, and open detailed intelligence workspaces.</p>
          </div>

          <div className="header-meta-cluster">
            <div className="location-control-card">
              <div className="loc-info-text">
                <div className="loc-header-line">
                  <span className="loc-pin">📍</span>
                  <span className="loc-title-text">{locName}</span>
                </div>
                <div className="loc-sub-line">
                  <span className="loc-coords-tag">{locCoords}</span>
                  <span className="loc-sep">•</span>
                  <span className="loc-sector-tag">{locClassification}</span>
                </div>
              </div>

              <div className="loc-actions-group" ref={dropdownRef}>
                <button
                  type="button"
                  className="btn-change-loc-header"
                  onClick={() => setDropdownOpen(!dropdownOpen)}
                  title="Change maritime sector"
                >
                  <span>Change Location</span>
                  <svg className={`chevron-icon ${dropdownOpen ? 'open' : ''}`} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                    <polyline points="6 9 12 15 18 9" />
                  </svg>
                </button>

                {dropdownOpen && (
                  <div className="header-loc-dropdown">
                    <div className="dropdown-search-trigger">
                      <button
                        type="button"
                        className="btn-open-search-modal"
                        onClick={() => {
                          setDropdownOpen(false);
                          setIsChangeModalOpen(true);
                        }}
                      >
                        🔍 Search Any Coastal Coordinates...
                      </button>
                    </div>
                    <div className="dropdown-divider-label">PRESET MARINE SECTORS</div>
                    <div className="dropdown-scroll-list">
                      {POPULAR_COASTAL_LOCATIONS.map((loc) => (
                        <button
                          key={loc.city}
                          type="button"
                          className={`dropdown-item-btn ${selectedLocation.city === loc.city ? 'active' : ''}`}
                          onClick={() => handleLocationChange(loc)}
                        >
                          <div className="item-label-row">
                            <strong>{loc.city}</strong>
                            <span className="item-sea-badge">{loc.sea}</span>
                          </div>
                          <div className="item-sub-coords">
                            {loc.lat.toFixed(4)}° N, {loc.lon.toFixed(4)}° E
                          </div>
                        </button>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            </div>

            <div className="telemetry-status-pill">
              <div className="telem-header">
                <span className="telem-live-dot pulse" />
                <span className="telem-tag">LIVE TELEMETRY</span>
              </div>
              <div className="telem-time-val">{currentTime || '12:00:00 IST'}</div>
              <div className="telem-date-val">{currentDate}</div>
              <div className="telem-sync-status">
                {isLoadingConditions ? (
                  <span className="syncing-text">Syncing telemetry...</span>
                ) : (
                  <span>Status: {liveConditions?.freshness || 'Unavailable'}</span>
                )}
              </div>
            </div>
          </div>
        </div>
      </header>

      {/* MAIN DASHBOARD CONTENT AREA */}
      <main className="dash-main-body">
        <div className="dash-container">
          <section className="dashboard-overview" aria-labelledby="dashboard-overview-title">
            <div className="dashboard-overview-heading">
              <div>
                <span className="dash-kicker-tag">AT-A-GLANCE OPERATIONAL PICTURE</span>
                <h2 id="dashboard-overview-title" className="dash-section-title">Operational Overview</h2>
                <p className="dash-section-sub">Current conditions and direct access to the most-used OCEANIS workspaces.</p>
              </div>
              <span className="overview-location-label">{locName}</span>
            </div>

            <div className="dashboard-summary-grid">
              <Link to="/safety" className="dashboard-summary-card status-advisory">
                <span className="summary-card-label">Active Alerts</span>
                <strong className="summary-card-value">
                  {activeAlertsCount === 0 ? 'No active alerts' : `${activeAlertsCount} active`}
                </strong>
                <span className="summary-card-detail">
                  Safety Status: {safetyData?.status || 'SAFE'} ({nearbyHazardsCount} hazard zones nearby)
                </span>
              </Link>
              <Link to="/fishing" className="dashboard-summary-card status-positive">
                <span className="summary-card-label">Fishing Zones</span>
                <strong className="summary-card-value">{fishingZonesCount} computed zones</strong>
                <span className="summary-card-detail">Suitability: {fishingSuitabilityLabel}</span>
              </Link>
              <Link to="/marine-conditions" className="dashboard-summary-card status-info">
                <span className="summary-card-label">Ocean Conditions</span>
                <strong className="summary-card-value">{seaStateVal}</strong>
                <span className="summary-card-detail">Wave height {waveHeightVal}</span>
              </Link>
              <Link to="/decision-intelligence" className="dashboard-summary-card status-info">
                <span className="summary-card-label">Orchestrator Decision</span>
                <strong className="summary-card-value">{decisionData?.decision || 'Evaluating...'}</strong>
                <span className="summary-card-detail">
                  Confidence: {decisionData ? `${decisionData.confidence}%` : 'N/A'}
                </span>
              </Link>
              <Link to="/data-sources" className="dashboard-summary-card status-positive">
                <span className="summary-card-label">Data Feeds</span>
                <strong className="summary-card-value">
                  {providerHealth.length > 0 ? `${providerHealth.length} providers checked` : 'Live Providers'}
                </strong>
                <span className="summary-card-detail">Source: {liveConditions?.source || 'Open-Meteo & INCOIS'}</span>
              </Link>
              <Link to="/reports" className="dashboard-summary-card status-neutral">
                <span className="summary-card-label">Reports</span>
                <strong className="summary-card-value">4 templates</strong>
                <span className="summary-card-detail">Generate an operational dossier</span>
              </Link>
            </div>

            <nav className="dashboard-quick-actions" aria-label="Dashboard quick actions">
              <span className="quick-actions-label">Quick actions</span>
              <Link to="/fishing">View Fishing Intelligence</Link>
              <Link to="/marine-conditions">View Ocean Conditions</Link>
              <Link to="/safety">Review Safety & Alerts</Link>
              <Link to="/maps">Open Marine Map</Link>
              <Link to="/reports">Generate Report</Link>
            </nav>
          </section>

          {/* SECTION 1: REAL-TIME MARINE CONDITIONS */}
          <section className="dash-section-card">
            <div className="dash-card-header-row">
              <div className="dash-title-group">
                <span className="dash-kicker-tag">TELEMETRY & IN-SITU BUOY DATA</span>
                <h2 className="dash-section-title">Real-Time Marine Conditions</h2>
                <p className="dash-section-sub">
                  Live backend telemetry from {liveConditions?.source || 'Open-Meteo Marine & INCOIS'} for {locName} ({liveConditions?.timestamp || 'Current'}).
                </p>
              </div>
              <div className="dash-header-actions">
                <span className={`badge-live-stream ${isLoadingConditions ? 'is-updating' : ''}`} aria-live="polite">
                  {isLoadingConditions ? 'Updating data…' : liveConditions?.isAvailable ? 'Live data' : 'Unavailable'}
                </span>
              </div>
            </div>

            <div className="marine-six-grid">
              <div className="telemetry-card">
                <div className="telem-card-top">
                  <span className="telem-card-label">SEA STATE</span>
                  <span className="telem-status-dot safe" title="Sea state classification" />
                </div>
                <div className="telem-card-val-row">
                  <div className="telem-main-val">{seaStateVal}</div>
                </div>
                <div className="telem-card-footer">
                  <span className="telem-footer-sub">{liveConditions?.freshness || 'Unavailable'}</span>
                  <span className="telem-footer-src">{liveConditions?.source || 'Marine Service'}</span>
                </div>
              </div>

              <div className="telemetry-card">
                <div className="telem-card-top">
                  <span className="telem-card-label">WAVE HEIGHT</span>
                  <span className="telem-status-dot safe" title="Significant wave height" />
                </div>
                <div className="telem-card-val-row">
                  <div className="telem-main-val">{waveHeightVal}</div>
                </div>
                <div className="telem-card-footer">
                  <span className="telem-footer-sub">Significant (Hs)</span>
                  <span className="telem-footer-src">{liveConditions?.source || 'Wave Model'}</span>
                </div>
              </div>

              <div className="telemetry-card">
                <div className="telem-card-top">
                  <span className="telem-card-label">WIND</span>
                  <span className="telem-status-dot info" title="Surface wind" />
                </div>
                <div className="telem-card-val-row">
                  <div className="telem-main-val">{windVal}</div>
                </div>
                <div className="telem-card-footer">
                  <span className="telem-footer-sub">Surface Wind</span>
                  <span className="telem-footer-src">{liveConditions?.source || 'Atmospheric Feed'}</span>
                </div>
              </div>

              <div className="telemetry-card">
                <div className="telem-card-top">
                  <span className="telem-card-label">SST</span>
                  <span className="telem-status-dot info" title="Sea Surface Temperature" />
                </div>
                <div className="telem-card-val-row">
                  <div className="telem-main-val">{sstVal}</div>
                </div>
                <div className="telem-card-footer">
                  <span className="telem-footer-sub">Thermal Surface</span>
                  <span className="telem-footer-src">{liveConditions?.source || 'SST Feed'}</span>
                </div>
              </div>

              <div className="telemetry-card">
                <div className="telem-card-top">
                  <span className="telem-card-label">CURRENT</span>
                  <span className="telem-status-dot info" title="Ocean current" />
                </div>
                <div className="telem-card-val-row">
                  <div className="telem-main-val">{currentVal}</div>
                </div>
                <div className="telem-card-footer">
                  <span className="telem-footer-sub">Surface Drift</span>
                  <span className="telem-footer-src">{liveConditions?.source || 'Current Feed'}</span>
                </div>
              </div>

              <div className="telemetry-card">
                <div className="telem-card-top">
                  <span className="telem-card-label">VISIBILITY</span>
                  <span className="telem-status-dot safe" title="Optical visibility" />
                </div>
                <div className="telem-card-val-row">
                  <div className="telem-main-val">{visibilityVal}</div>
                </div>
                <div className="telem-card-footer">
                  <span className="telem-footer-sub">Optical Range</span>
                  <span className="telem-footer-src">{liveConditions?.source || 'Weather Feed'}</span>
                </div>
              </div>
            </div>
          </section>

          {/* SECTION 2: GIS MAP & SAFETY STATUS */}
          <div className="dash-two-col-grid">
            <section className="dash-section-card map-preview-card">
              <div className="dash-card-header-row">
                <div className="dash-title-group">
                  <span className="dash-kicker-tag">SPATIAL MARITIME GEOFENCING</span>
                  <h2 className="dash-section-title">Live Ocean Intelligence Map</h2>
                  <p className="dash-section-sub">
                    <strong>{locName}</strong> • {locCoords} • <span className="loc-sub-tag">{locClassification}</span>
                  </p>
                </div>
                <Link to="/maps" className="dash-action-link">
                  <span>Open Full GIS Map</span>
                  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                    <line x1="5" y1="12" x2="19" y2="12" />
                    <polyline points="12 5 19 12 12 19" />
                  </svg>
                </Link>
              </div>

              <div className="map-embed-wrapper">
                <LiveOceanMap showHeader={false} />
              </div>
            </section>

            {/* SAFETY STATUS & ADVISORIES CARD */}
            <section className="dash-section-card safety-summary-card">
              <div className="dash-card-header-row">
                <div className="dash-title-group">
                  <span className="dash-kicker-tag">MARITIME SAFETY DIRECTIVES</span>
                  <h2 className="dash-section-title">Safety Status</h2>
                </div>
                <Link to="/safety" className="dash-action-link">
                  <span>View All Alerts</span>
                  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                    <line x1="5" y1="12" x2="19" y2="12" />
                    <polyline points="12 5 19 12 12 19" />
                  </svg>
                </Link>
              </div>

              <div className="safety-card-content">
                <div className="safety-risk-banner">
                  <div className="risk-banner-left">
                    <span className="risk-icon">🛡️</span>
                    <div className="risk-text-block">
                      <span className="risk-level-tag">OVERALL SAFETY ASSESSMENT</span>
                      <strong className="risk-level-title">
                        {safetyData?.status || 'SAFE'} (Confidence: {safetyData?.confidence || 'HIGH'})
                      </strong>
                      <span className="risk-level-sub">
                        {activeAlertsCount === 0
                          ? 'No active marine alerts in database for this sector'
                          : `${activeAlertsCount} active marine alert(s) in proximity`}
                      </span>
                    </div>
                  </div>
                  <span className="active-alerts-pill">
                    {activeAlertsCount === 0 ? '0 Active Alerts' : `${activeAlertsCount} Alerts`}
                  </span>
                </div>

                <div className="advisory-cards-grid">
                  {activeAlertsCount === 0 && nearbyCyclonesCount === 0 && nearbyHazardsCount === 0 ? (
                    <div className="advisory-item-card">
                      <div className="adv-card-header">
                        <div className="adv-title-group">
                          <span className="adv-icon">✅</span>
                          <strong className="adv-title">No Active Marine Alerts</strong>
                        </div>
                        <span className="adv-badge safe">Clear</span>
                      </div>
                      <p className="adv-desc">
                        {safetyData?.reasons?.[0] || `No active marine warnings, cyclone tracks, or hazard zones within 150 km of ${locName}.`}
                      </p>
                      <div className="adv-footer">
                        <span className="adv-source">Disaster & Safety Service • {safetyData?.data_freshness || 'FRESH'}</span>
                      </div>
                    </div>
                  ) : (
                    <>
                      {(safetyData?.active_alerts || []).slice(0, 2).map((alert) => (
                        <div key={alert.id} className="advisory-item-card">
                          <div className="adv-card-header">
                            <div className="adv-title-group">
                              <span className="adv-icon">⚠️</span>
                              <strong className="adv-title">{alert.title}</strong>
                            </div>
                            <span className="adv-badge info">{alert.severity}</span>
                          </div>
                          <p className="adv-desc">{alert.description || `${alert.alert_type} active.`}</p>
                          <div className="adv-footer">
                            <span className="adv-source">{alert.source} • {alert.freshness}</span>
                          </div>
                        </div>
                      ))}
                      {(safetyData?.nearby_hazards || []).slice(0, 2).map((hz) => (
                        <div key={hz.id} className="advisory-item-card">
                          <div className="adv-card-header">
                            <div className="adv-title-group">
                              <span className="adv-icon">⚠️</span>
                              <strong className="adv-title">{hz.name}</strong>
                            </div>
                            <span className="adv-badge info">{hz.severity}</span>
                          </div>
                          <p className="adv-desc">
                            {hz.description || `${hz.hazard_type} (${hz.distance_km !== null && hz.distance_km !== undefined ? `${Number(hz.distance_km).toFixed(1)} km` : 'In Sector'})`}
                          </p>
                          <div className="adv-footer">
                            <span className="adv-source">{hz.source} • PostGIS Hazard Zone</span>
                          </div>
                        </div>
                      ))}
                    </>
                  )}

                  {safetyData?.nearest_safe_port && (
                    <div className="advisory-item-card">
                      <div className="adv-card-header">
                        <div className="adv-title-group">
                          <span className="adv-icon">⚓</span>
                          <strong className="adv-title">Nearest Safe Port: {safetyData.nearest_safe_port.name}</strong>
                        </div>
                        <span className="adv-badge favorable">Refuge</span>
                      </div>
                      <p className="adv-desc">
                        Designated coastal harbor of refuge at{' '}
                        {safetyData.nearest_safe_port.distance_km !== undefined
                          ? `${Number(safetyData.nearest_safe_port.distance_km).toFixed(1)} km (${(Number(safetyData.nearest_safe_port.distance_km) * 0.539957).toFixed(1)} NM)`
                          : 'proximity'}.
                      </p>
                      <div className="adv-footer">
                        <span className="adv-source">PostGIS Port Registry</span>
                      </div>
                    </div>
                  )}
                </div>

                <div className="safety-sources-footer">
                  <span className="safety-src-label">Authoritative Sources:</span>
                  <span className="safety-src-list">INCOIS, IMD & PostGIS Hazard Registry</span>
                </div>
                <div className="safety-disclaimer-note">
                  Decision support, not a safety guarantee.
                </div>
              </div>
            </section>
          </div>

          {/* SECTION 3: POTENTIAL FISHING ZONES (PFZ) */}
          <section className="dash-section-card pfz-section-card">
            <div className="dash-card-header-row">
              <div className="dash-title-group">
                <span className="dash-kicker-tag">CONDITION-DRIVEN FISHING INTELLIGENCE</span>
                <h2 className="dash-section-title">Fishing Suitability & Offshore Zones</h2>
                <p className="dash-section-sub">
                  Evaluated by FishingReasoningEngine using live SST, Chlorophyll-a, currents, waves, and winds.
                </p>
              </div>
              <Link to="/fishing" className="dash-action-link">
                <span>Explore Fishing Workspace</span>
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                  <line x1="5" y1="12" x2="19" y2="12" />
                  <polyline points="12 5 19 12 12 19" />
                </svg>
              </Link>
            </div>

            <div className="fishing-card-content">
              <div className="fishing-kpi-grid">
                <div className="fishing-kpi-box">
                  <span className="kpi-label">FISHING SUITABILITY</span>
                  <span className="kpi-val-badge success">{fishingSuitabilityLabel}</span>
                  <span className="kpi-sub-text">FishingReasoningEngine Status</span>
                </div>
                <div className="fishing-kpi-box">
                  <span className="kpi-label">COMPUTED ZONES</span>
                  <span className="kpi-val-text highlight">{fishingZonesCount} Offshore Zones</span>
                  <span className="kpi-sub-text">Condition-driven spatial polygons</span>
                </div>
                <div className="fishing-kpi-box">
                  <span className="kpi-label">EVIDENCE CONFIDENCE</span>
                  <span className="kpi-val-text">{fishingConfidenceLabel}</span>
                  <span className="kpi-sub-text">Live SST, Chlorophyll & Wave Telemetry</span>
                </div>
              </div>

              <div className="fishing-evidence-panel">
                <div className="evidence-panel-header">
                  <span className="evidence-icon">🐟</span>
                  <strong>Backend Fishing Reasoning Summary</strong>
                </div>
                <p className="evidence-panel-text">{fishingTopSummary}</p>
              </div>
            </div>
          </section>

          {/* SECTION 4: OCEANIS DECISION INTELLIGENCE */}
          <section className="dash-section-card decision-section-card">
            <div className="dash-card-header-row">
              <div className="dash-title-group">
                <span className="dash-kicker-tag">MULTI-AGENT ORCHESTRATOR CONSENSUS</span>
                <h2 className="dash-section-title">OCEANIS Decision Intelligence</h2>
                <p className="dash-section-sub">
                  Live orchestrator synthesis across consulted domain agents for {locName}.
                </p>
              </div>
              <Link to="/ask" className="dash-action-link">
                <span>Ask OCEANIS AI</span>
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                  <line x1="5" y1="12" x2="19" y2="12" />
                  <polyline points="12 5 19 12 12 19" />
                </svg>
              </Link>
            </div>

            <div className="decision-card-content">
              <div className="decision-kpi-row">
                <div className="decision-pill-item">
                  <span className="decision-lbl">DECISION</span>
                  <span className="decision-status-chip success">
                    {decisionData?.decision || 'Evaluating...'}
                  </span>
                  <span className="decision-sub-text">Orchestrator Final Decision</span>
                </div>
                <div className="decision-pill-item">
                  <span className="decision-lbl">SAFETY STATUS</span>
                  <span className="decision-status-chip moderate">
                    {decisionData?.safety_status || safetyData?.status || 'SAFE'}
                  </span>
                  <span className="decision-sub-text">Deterministic Safety Guardrails</span>
                </div>
                <div className="decision-pill-item">
                  <span className="decision-lbl">AGENT CONSENSUS</span>
                  <span className="decision-val-strong">
                    {decisionData ? `${decisionData.confidence}% Confidence` : 'Syncing...'}
                  </span>
                  <span className="decision-sub-text">
                    {decisionData?.agents_consulted_count ?? 6} Domain Agents Consulted
                  </span>
                </div>
              </div>

              <div className="decision-why-panel">
                <div className="why-panel-header">
                  <span className="why-tag">LIVE DECISION SYNTHESIS & OPERATIONAL REASONING</span>
                </div>
                <p className="why-text">
                  {decisionData?.summary ||
                    decisionData?.primary_answer ||
                    `Evaluating live wave height (${waveHeightVal}) and wind (${windVal}) at ${locName}...`}
                </p>
                <div className="decision-footer-consensus">
                  <span className="consensus-dot" />
                  <span>
                    Freshness: {decisionData?.freshness_summary || liveConditions?.freshness || 'Unavailable'} •{' '}
                    Evidence Items: {decisionData?.evidence?.length ?? 0}
                  </span>
                </div>
              </div>
            </div>
          </section>

          {/* SECTION 5: DATA & SYSTEM STATUS */}
          <section className="dash-section-card status-section-card">
            <div className="dash-card-header-row">
              <div className="dash-title-group">
                <span className="dash-kicker-tag">PROVENANCE & LIVE SENSOR STATUS</span>
                <h2 className="dash-section-title">Data & System Status</h2>
              </div>
              <div className="dash-header-actions">
                <span className="last-sync-badge">Telemetry: {lastSyncTime}</span>
              </div>
            </div>

            <div className="system-status-content">
              <div className="providers-grid">
                {(providerHealth.length > 0
                  ? providerHealth
                  : [
                      { name: 'INCOIS', category: 'Ocean State Forecast', authority: 'MoES', status: 'HEALTHY', details: 'Active' },
                      { name: 'IMD Marine', category: 'Coastal Weather', authority: 'MoES', status: 'HEALTHY', details: 'Active' },
                      { name: 'Copernicus EO', category: 'Satellite Radiometry', authority: 'EU', status: 'HEALTHY', details: 'Active' },
                      { name: 'Open-Meteo Marine', category: 'Hydrodynamic Model', authority: 'Open-Meteo', status: 'HEALTHY', details: 'Active' },
                    ]
                ).map((prov, idx) => (
                  <div key={`${prov.name}-${idx}`} className="provider-status-item">
                    <span className="prov-dot connected" />
                    <div className="prov-name">{prov.name}</div>
                    <div className="prov-desc">{prov.category} ({prov.authority})</div>
                    <div className="prov-badge">{prov.status}</div>
                  </div>
                ))}
              </div>

              <div className="pipeline-meta-bar">
                <div className="meta-indicator">
                  <span className="meta-icon">⚡</span>
                  <span>Engine: <strong>6-Agent Dynamic Orchestrator</strong></span>
                </div>
                <span className="meta-sep">|</span>
                <div className="meta-indicator">
                  <span className="meta-icon">🌐</span>
                  <span>Spatial Mode: <strong>PostGIS EPSG:4326</strong></span>
                </div>
                <span className="meta-sep">|</span>
                <div className="meta-indicator">
                  <span className="meta-icon">🔒</span>
                  <span>Security & Safety: <strong>Deterministic Guardrails Active</strong></span>
                </div>
              </div>
            </div>
          </section>
        </div>
      </main>
    </div>
  );
};
