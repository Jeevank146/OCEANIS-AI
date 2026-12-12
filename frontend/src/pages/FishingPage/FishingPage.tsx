import React, { useEffect, useMemo, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useLocationContext } from '../../context/LocationContext';
import {
  assessFishingOperation,
  fetchDynamicMarineConditions,
  fetchFishingZonesGeoJSON,
  type DynamicMarineConditionsData,
  type FishingAssessmentContract,
  type PFZZoneContract,
  type GeoJSONFeatureCollection,
} from '../../services/api';
import './FishingPage.css';

interface ActiveZoneView {
  id: string;
  name: string;
  distance: number;
  bearing: string;
  score: number;
  suitabilityClass: string;
  suitabilityStatus: string;
  safetyStatus: string;
  confidence: string;
  sstGrad: string;
  chlorophyll: string;
  depth: string;
  fuelEstimate: string;
  recommendation: string;
  reasons: string[];
  warnings: string[];
  source: string;
  timestamp: string;
}

export const FishingPage: React.FC = () => {
  const navigate = useNavigate();
  const { selectedLocation, activeValidation } = useLocationContext();

  const [selectedZone, setSelectedZone] = useState<string>('');
  const [vesselType, setVesselType] = useState<string>('small_boat');
  const [targetDistance, setTargetDistance] = useState<number>(12.0);
  const [isLoading, setIsLoading] = useState<boolean>(false);

  const [dynamicZones, setDynamicZones] = useState<ActiveZoneView[]>([]);
  const [marineTelemetry, setMarineTelemetry] = useState<DynamicMarineConditionsData | null>(null);
  const [fishingAssessment, setFishingAssessment] = useState<FishingAssessmentContract | null>(null);
  const [zonesMetadata, setZonesMetadata] = useState<Record<string, any> | null>(null);
  const [pfzNotes, setPfzNotes] = useState<string>('');

  const locationName = selectedLocation.name || activeValidation.location_name || '';
  const latitude = activeValidation.latitude ?? (selectedLocation.name ? selectedLocation.lat : undefined);
  const longitude = activeValidation.longitude ?? (selectedLocation.name ? selectedLocation.lon : undefined);
  const isInland =
    activeValidation.status === 'INLAND' ||
    selectedLocation.region === 'Inland Area' ||
    (!activeValidation.is_coastal && !activeValidation.is_marine && Boolean(locationName));
  const hasLocation =
    Boolean(locationName) &&
    latitude !== undefined &&
    longitude !== undefined &&
    activeValidation.status !== 'UNRESOLVED';

  // Dynamically load marine telemetry, FishingAgent assessment, and P1 Dynamic Fishing Zones GeoJSON from backend
  useEffect(() => {
    let isMounted = true;

    if (!hasLocation || isInland || latitude === undefined || longitude === undefined) {
      setDynamicZones([]);
      setMarineTelemetry(null);
      setFishingAssessment(null);
      setZonesMetadata(null);
      setPfzNotes('');
      setSelectedZone('');
      return;
    }

    async function loadFishingData() {
      setIsLoading(true);
      try {
        const [telemetryRes, assessmentRes, geojsonRes] = await Promise.allSettled([
          fetchDynamicMarineConditions(latitude!, longitude!, locationName),
          assessFishingOperation({
            latitude: latitude!,
            longitude: longitude!,
            vessel_type: vesselType,
          }),
          fetchFishingZonesGeoJSON(latitude!, longitude!, vesselType),
        ]);

        if (!isMounted) return;

        let activeTelemetry: DynamicMarineConditionsData | null = null;
        if (telemetryRes.status === 'fulfilled') {
          activeTelemetry = telemetryRes.value;
          setMarineTelemetry(telemetryRes.value);
        }

        let currentAssessment: FishingAssessmentContract | null = null;
        if (assessmentRes.status === 'fulfilled') {
          currentAssessment = assessmentRes.value;
          setFishingAssessment(assessmentRes.value);
          setPfzNotes(assessmentRes.value.pfz?.notes || '');
        }

        // Populate dynamic zones from backend /api/v1/geospatial/fishing-zones (SpatialLayersService + FishingReasoningEngine)
        if (geojsonRes.status === 'fulfilled') {
          const fc: GeoJSONFeatureCollection = geojsonRes.value;
          setZonesMetadata(fc.metadata || null);
          const polygonFeatures = (fc.features || []).filter(
            (f) => f.geometry?.type === 'Polygon' || f.geometry?.type === 'MultiPolygon'
          );

          if (polygonFeatures.length > 0) {
            const mappedZones: ActiveZoneView[] = polygonFeatures.map((feat, idx) => {
              const p = feat.properties || {};
              const distNm = p.distance_from_coast_nm ?? p.distance_nm ?? 10.0;
              const rawScore = typeof p.suitability_score === 'number' ? p.suitability_score : 0;
              const displayScore = rawScore <= 1.0 && rawScore > 0 ? Math.round(rawScore * 100) : Math.round(rawScore);
              return {
                id: String(feat.id || p.zone_id || `zone-${idx + 1}`),
                name: p.name || p.zone_name || `Fishing Sector ${idx + 1}`,
                distance: Number(distNm),
                bearing: p.bearing || p.sector_orientation || 'Offshore Shelf',
                score: displayScore,
                suitabilityClass: p.suitability_class || p.zone_classification || 'MODERATE_POTENTIAL_ZONE',
                suitabilityStatus: p.suitability_status || currentAssessment?.overall_suitability?.status || 'CAUTION',
                safetyStatus: p.safety_status || currentAssessment?.safety_status || 'CAUTION',
                confidence: p.confidence || currentAssessment?.confidence?.level || 'MEDIUM',
                sstGrad:
                  p.sst_c !== null && p.sst_c !== undefined
                    ? `${p.sst_c}°C SST`
                    : activeTelemetry?.sea_surface_temperature_c !== null && activeTelemetry?.sea_surface_temperature_c !== undefined
                    ? `${activeTelemetry.sea_surface_temperature_c}°C SST`
                    : 'SST Unavailable',
                chlorophyll:
                  p.chlorophyll_a_mg_m3 !== null && p.chlorophyll_a_mg_m3 !== undefined
                    ? `${p.chlorophyll_a_mg_m3} mg/m³ Chl-a (${p.ocean_colour || 'Optical'})`
                    : 'Chlorophyll-a Unavailable',
                depth:
                  p.wave_height_m !== null && p.wave_height_m !== undefined
                    ? `Hs ${p.wave_height_m}m • Wind ${p.wind_speed_kmh ?? 'N/A'} km/h`
                    : 'Shelf Zone',
                fuelEstimate: `${Math.round(Number(distNm) * 2.2)} Litres`,
                recommendation:
                  p.recommendation ||
                  currentAssessment?.recommendation ||
                  (Array.isArray(p.reasons) && p.reasons.length > 0 ? p.reasons[0] : 'Verify marine conditions before departure.'),
                reasons: Array.isArray(p.reasons) ? p.reasons : currentAssessment?.reasons || [],
                warnings: Array.isArray(p.warnings) ? p.warnings : [],
                source: p.source || fc.metadata?.source || 'FishingReasoningEngine & PostGIS',
                timestamp: p.timestamp || fc.metadata?.timestamp || new Date().toISOString(),
              };
            });
            setDynamicZones(mappedZones);
            setSelectedZone(mappedZones[0].id);
            setTargetDistance(mappedZones[0].distance);
            return;
          }
        }

        // Fallback to assessment.pfz.zones if present
        if (currentAssessment?.pfz?.zones && currentAssessment.pfz.zones.length > 0) {
          const mappedZones: ActiveZoneView[] = currentAssessment.pfz.zones.map((z: PFZZoneContract, idx: number) => ({
            id: z.id || `zone-${idx + 1}`,
            name: z.name,
            distance: z.distance ?? 12.0,
            bearing: z.bearing || 'Offshore Shelf',
            score: z.score ?? 0,
            suitabilityClass: currentAssessment?.overall_suitability?.status || 'EVALUATED',
            suitabilityStatus: currentAssessment?.overall_suitability?.status || 'EVALUATED',
            safetyStatus: currentAssessment?.safety_status || 'CAUTION',
            confidence: currentAssessment?.confidence?.level || 'MEDIUM',
            sstGrad: z.sstGrad || 'Observed SST',
            chlorophyll: z.chlorophyll || 'Observed Chlorophyll-a',
            depth: z.depth || 'Coastal shelf',
            fuelEstimate: z.fuelEstimate || '30 Litres',
            recommendation: z.recommendation || currentAssessment?.recommendation || '',
            reasons: currentAssessment?.reasons || [],
            warnings: [],
            source: 'INCOIS PFZ / Fishing Agent',
            timestamp: new Date().toISOString(),
          }));
          setDynamicZones(mappedZones);
          setSelectedZone(mappedZones[0].id);
          setTargetDistance(mappedZones[0].distance);
        } else {
          setDynamicZones([]);
          setSelectedZone('');
        }
      } catch (err) {
        if (isMounted) {
          console.warn('Dynamic fishing data retrieval note:', err);
          setDynamicZones([]);
          setSelectedZone('');
        }
      } finally {
        if (isMounted) {
          setIsLoading(false);
        }
      }
    }

    loadFishingData();

    return () => {
      isMounted = false;
    };
  }, [hasLocation, isInland, latitude, longitude, locationName, vesselType]);

  const activeZoneData = useMemo<ActiveZoneView>(() => {
    if (dynamicZones.length > 0) {
      return dynamicZones.find((z) => z.id === selectedZone) || dynamicZones[0];
    }

    const backendScore =
      fishingAssessment?.overall_suitability?.score !== undefined && fishingAssessment?.overall_suitability?.score !== null
        ? fishingAssessment.overall_suitability.score <= 1.0
          ? Math.round(fishingAssessment.overall_suitability.score * 100)
          : Math.round(fishingAssessment.overall_suitability.score)
        : 0;

    const sstVal = fishingAssessment?.key_conditions?.sea_surface_temperature_c ?? marineTelemetry?.sea_surface_temperature_c;
    const chlVal = fishingAssessment?.key_conditions?.chlorophyll_a_mg_m3;
    const waveVal = fishingAssessment?.key_conditions?.wave_height_m ?? marineTelemetry?.wave_height_m;

    return {
      id: 'dynamic-sector',
      name: locationName || 'Selected Marine Sector',
      distance: targetDistance,
      bearing: 'Offshore Fairway',
      score: backendScore,
      suitabilityClass: fishingAssessment?.overall_suitability?.status || 'INSUFFICIENT_DATA',
      suitabilityStatus: fishingAssessment?.overall_suitability?.status || 'INSUFFICIENT_DATA',
      safetyStatus: fishingAssessment?.safety_status || 'UNKNOWN',
      confidence: fishingAssessment?.confidence?.level || 'LOW',
      sstGrad: sstVal !== null && sstVal !== undefined ? `${sstVal}°C observed SST` : 'SST telemetry unavailable',
      chlorophyll: chlVal !== null && chlVal !== undefined ? `${chlVal} mg/m³ Chl-a` : 'Chlorophyll telemetry unavailable',
      depth: waveVal !== null && waveVal !== undefined ? `Hs ${waveVal}m` : 'Wave telemetry unavailable',
      fuelEstimate: `${(targetDistance * 2.2).toFixed(0)} Litres`,
      recommendation: fishingAssessment?.recommendation || 'Select a coastal location to run backend fishing assessment.',
      reasons: fishingAssessment?.reasons || [],
      warnings: [],
      source: 'OCEANIS FishingReasoningEngine',
      timestamp: new Date().toISOString(),
    };
  }, [dynamicZones, selectedZone, marineTelemetry, fishingAssessment, locationName, targetDistance]);

  const handleLaunchAgentQuery = (targetName: string) => {
    navigate('/ask-oceanis', {
      state: { initialQuery: `Evaluate fishing suitability, safety status, and environmental factors for ${targetName}` },
    });
  };

  // Strict backend suitability factors from FishingReasoningEngine (no frontend scoring algorithm)
  const backendFactors = useMemo(() => {
    return fishingAssessment?.overall_suitability?.factors || [];
  }, [fishingAssessment]);

  const overallBackendScorePct = useMemo(() => {
    if (isInland || !hasLocation) return null;
    if (dynamicZones.length > 0) return activeZoneData.score;
    const raw = fishingAssessment?.overall_suitability?.score;
    if (raw === null || raw === undefined) return null;
    return raw <= 1.0 ? Math.round(raw * 100) : Math.round(raw);
  }, [isInland, hasLocation, dynamicZones.length, activeZoneData.score, fishingAssessment]);

  return (
    <div className="ocean-page-container">
      {/* Header Banner */}
      <header className="page-header-banner">
        <div className="page-header-main">
          <div className="page-breadcrumbs">
            <Link to="/" className="page-breadcrumb-crumb">Home</Link>
            <span className="page-breadcrumb-sep">/</span>
            <span className="page-breadcrumb-current">Fishing Intelligence</span>
          </div>
          <h1 className="page-title">
            Condition-Driven Fishing Suitability & Marine Zone Intelligence
            <span className="page-title-badge badge-agent">
              {isLoading ? 'Evaluating...' : `Suitability: ${activeZoneData.suitabilityStatus}`}
            </span>
          </h1>
          <p className="page-subtitle">
            Backend-computed fishing suitability powered by FishingDataCollector, FishingReasoningEngine, and PostGIS spatial zone containment.
          </p>
        </div>
        <div className="page-header-actions">
          <button
            type="button"
            className="btn-page-action primary"
            onClick={() => handleLaunchAgentQuery(activeZoneData.name)}
          >
            <span>Ask Fishing Agent</span>
          </button>
        </div>
      </header>

      {/* Main Grid Layout */}
      <div className="fishing-layout-grid">
        {/* Left Column: Zone Selector + Backend Explainability */}
        <div className="fishing-left-col">
          {/* Zone Selector Card */}
          <div className="ocean-card fishing-zones-card">
            <div className="card-top-header">
              <h3>Condition-Driven Offshore Fishing Zones</h3>
              <span className="badge-source">FishingReasoningEngine & PostGIS</span>
            </div>
            <p className="card-desc">
              {zonesMetadata?.scientific_disclaimer ||
                'Select an offshore zone computed by the backend FishingReasoningEngine to inspect suitability score, safety status, and environmental reasons.'}
            </p>

            {isInland ? (
              <div className="zone-empty-state">
                <span className="zone-empty-icon">⚠️</span>
                <h4 className="zone-empty-title">Marine fishing zones blocked for inland location</h4>
                <p className="zone-empty-desc">
                  Selected location ({locationName || 'Inland Sector'}) is inland
                  {activeValidation.distance_to_coast_km
                    ? ` (~${Math.round(activeValidation.distance_to_coast_km)} km from nearest coast)`
                    : ''}. Fishing suitability and offshore zones are only computed for coastal and marine coordinates.
                </p>
              </div>
            ) : !hasLocation ? (
              <div className="zone-empty-state">
                <span className="zone-empty-icon">📍</span>
                <h4 className="zone-empty-title">No location selected</h4>
                <p className="zone-empty-desc">
                  Select an operational coastal location or port to evaluate condition-driven fishing zones.
                </p>
              </div>
            ) : dynamicZones.length === 0 ? (
              <div className="zone-empty-state">
                <span className="zone-empty-icon">ℹ️</span>
                <h4 className="zone-empty-title">No active fishing zones returned for this location</h4>
                <p className="zone-empty-desc">
                  {pfzNotes ||
                    'Official INCOIS Potential Fishing Zone (PFZ) advisory data is currently unavailable for this sector.'}
                </p>
              </div>
            ) : (
              <div className="zone-button-list">
                {dynamicZones.map((zone) => (
                  <button
                    key={zone.id}
                    type="button"
                    className={`zone-select-btn ${selectedZone === zone.id ? 'active' : ''}`}
                    onClick={() => {
                      setSelectedZone(zone.id);
                      setTargetDistance(zone.distance);
                    }}
                  >
                    <div className="zone-btn-left">
                      <span className="zone-badge-score">{zone.score}%</span>
                      <div className="zone-btn-meta">
                        <strong>{zone.name}</strong>
                        <span className="zone-sub">
                          {zone.distance} NM • {zone.suitabilityClass} • Safety: {zone.safetyStatus}
                        </span>
                      </div>
                    </div>
                    <span className="zone-chevron">›</span>
                  </button>
                ))}
              </div>
            )}
          </div>

          {/* What-If Fishing Scenario Action Card */}
          <div className="ocean-card whatif-fishing-card">
            <div className="whatif-fishing-header">
              <div className="whatif-fishing-title-group">
                <span className="whatif-fishing-icon">⏱️</span>
                <div>
                  <h3 className="whatif-fishing-title">What-If Fishing Scenario</h3>
                  <span className="whatif-badge-sim">SIMULATION</span>
                </div>
              </div>
            </div>
            <p className="whatif-fishing-desc">
              Compare different fishing times or fishing zones and understand how marine conditions, suitability, confidence and risk may change.
            </p>
            <div className="whatif-fishing-action">
              <Link to="/what-if" className="btn-run-whatif-fishing">
                <span>Run What-If Analysis</span>
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
                  <line x1="5" y1="12" x2="19" y2="12" />
                  <polyline points="12 5 19 12 12 19" />
                </svg>
              </Link>
            </div>
          </div>

          {/* Explainability Engine: Direct Backend Reasons & Warnings */}
          <div className="ocean-card explainability-card">
            <div className="card-top-header">
              <h3>Backend Fishing Reasoning & Explainability</h3>
              <span className="badge-provenance">Confidence: {activeZoneData.confidence}</span>
            </div>
            <h4 className="explain-target-title">
              {isInland
                ? 'Inland Location — Ocean Physics Not Applicable'
                : `${activeZoneData.name} (${activeZoneData.suitabilityClass})`}
            </h4>

            <div className="explain-pillars-list">
              {(activeZoneData.reasons.length > 0
                ? activeZoneData.reasons
                : fishingAssessment?.reasons || ['Awaiting backend fishing reasoning telemetry.']
              ).map((reasonText, idx) => (
                <div key={idx} className="explain-pillar">
                  <div className="pillar-num">{String(idx + 1).padStart(2, '0')}</div>
                  <div className="pillar-content">
                    <strong>Reason {idx + 1}</strong>
                    <p>{reasonText}</p>
                  </div>
                </div>
              ))}

              {activeZoneData.warnings && activeZoneData.warnings.length > 0 && (
                <div className="explain-pillar" style={{ borderLeft: '3px solid #dc2626', paddingLeft: '0.5rem' }}>
                  <div className="pillar-num">⚠️</div>
                  <div className="pillar-content">
                    <strong>Spatial & Safety Warnings</strong>
                    <p>{activeZoneData.warnings.join(' • ')}</p>
                  </div>
                </div>
              )}
            </div>

            <div className="operational-recommendation-box">
              <span className="rec-icon">💡</span>
              <div className="rec-text">
                <strong>Backend Recommendation ({activeZoneData.safetyStatus}):</strong>{' '}
                {isInland
                  ? 'Marine fishing operations are blocked for inland locations. Select a coastal port.'
                  : fishingAssessment?.explanation || activeZoneData.recommendation}
              </div>
            </div>
          </div>
        </div>

        {/* Right Column: Backend Suitability Factors + Vessel & Zone Summary */}
        <div className="fishing-right-col">
          {/* Backend Suitability Factors Card (replaces client-side heuristic) */}
          <div className="ocean-card species-card">
            <div className="card-top-header">
              <h3>Backend Multi-Factor Suitability Breakdown</h3>
              <span className="badge-model">FishingReasoningEngine</span>
            </div>

            {isInland || !hasLocation ? (
              <div style={{ padding: '1rem', color: '#64748b' }}>
                Select a coastal or offshore location to view backend FishingReasoningEngine factor evaluations.
              </div>
            ) : backendFactors.length === 0 ? (
              <div style={{ padding: '1rem', color: '#64748b' }}>
                {isLoading ? 'Loading backend suitability factors...' : 'No suitability factors returned by backend.'}
              </div>
            ) : (
              <div className="species-list">
                {backendFactors.map((factor, idx) => {
                  const statusUpper = (factor.status || '').toUpperCase();
                  const barPct =
                    statusUpper.includes('FAVORABLE') || statusUpper.includes('SAFE') || statusUpper.includes('CLEAR')
                      ? 88
                      : statusUpper.includes('MODERATE') || statusUpper.includes('CAUTION')
                      ? 60
                      : statusUpper.includes('UNFAVORABLE') || statusUpper.includes('WARNING') || statusUpper.includes('CRITICAL')
                      ? 25
                      : 45;
                  return (
                    <div key={`${factor.name}-${idx}`} className="species-item">
                      <div className="species-header">
                        <div>
                          <strong className="sp-name">{factor.name.replace(/_/g, ' ').toUpperCase()}</strong>
                          <span className="sp-sci">Impact: {factor.impact}</span>
                        </div>
                        <div className="sp-score-box">
                          <span className="sp-score-num">{factor.status}</span>
                          <span className="sp-score-label">Backend Factor</span>
                        </div>
                      </div>
                      <div className="sp-progress-track">
                        <div
                          className="sp-progress-bar"
                          style={{
                            width: `${barPct}%`,
                            background:
                              barPct >= 80 ? '#16a34a' : barPct >= 55 ? '#0284c7' : '#dc2626',
                          }}
                        />
                      </div>
                      <p className="sp-habitat">{factor.summary}</p>
                    </div>
                  );
                })}
              </div>
            )}

            {/* Official PFZ Status Notice */}
            <div style={{ marginTop: '1rem', padding: '0.75rem', background: '#f8fafc', borderRadius: '8px', fontSize: '0.85rem' }}>
              <strong>Official PFZ Feed Status ({fishingAssessment?.pfz?.status || 'UNAVAILABLE'}):</strong>{' '}
              {pfzNotes ||
                'Condition-driven suitability zones are derived from live SST, Chlorophyll-a, currents, waves, and winds via FishingReasoningEngine.'}
            </div>
          </div>

          {/* Vessel Category & Backend Suitability Summary */}
          <div className="ocean-card fuel-calc-card">
            <div className="card-top-header">
              <h3>Vessel Class & Zone Telemetry Summary</h3>
              <span className="badge-tool">{activeZoneData.source}</span>
            </div>
            <div className="calc-inputs-grid">
              <div className="calc-field">
                <label>Vessel Category (Sent to Backend Reasoning Engine)</label>
                <select
                  value={vesselType}
                  onChange={(e) => setVesselType(e.target.value)}
                  className="calc-select"
                >
                  <option value="small_boat">Small Motorized Craft / Artisanal</option>
                  <option value="trawler">Mechanized Trawler</option>
                  <option value="deep_sea">Deep-Sea / Multi-Day Vessel</option>
                </select>
              </div>

              <div className="calc-field">
                <label>Selected Zone Distance: {targetDistance} NM</label>
                <input
                  type="range"
                  min="4"
                  max="40"
                  step="0.5"
                  value={targetDistance}
                  onChange={(e) => setTargetDistance(parseFloat(e.target.value))}
                  className="calc-slider"
                  disabled={isInland}
                />
              </div>
            </div>

            <div className="calc-results-strip">
              <div className="calc-res-item">
                <span className="res-label">Backend Score</span>
                <span className="res-val highlight">
                  {overallBackendScorePct !== null ? `${overallBackendScorePct}%` : 'UNAVAILABLE'}
                </span>
              </div>
              <div className="calc-res-item">
                <span className="res-label">Safety Status</span>
                <span className="res-val">
                  {isInland ? 'INLAND BLOCKED' : activeZoneData.safetyStatus}
                </span>
              </div>
              <div className="calc-res-item">
                <span className="res-label">Confidence</span>
                <span className="res-val">
                  {isInland ? 'N/A' : activeZoneData.confidence}
                </span>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};

export default FishingPage;
