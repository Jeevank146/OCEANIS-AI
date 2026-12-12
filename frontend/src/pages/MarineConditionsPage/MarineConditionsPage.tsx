import React, { useState, useEffect, useMemo } from 'react';
import { Link } from 'react-router-dom';
import { useLocationContext } from '../../context/LocationContext';
import {
  fetchDynamicMarineConditions,
  fetchMarineIntelligence,
  assessMarineConditionsAgent,
  fetchEarthObservations,
  type DynamicMarineConditionsData,
  type MultiSourceMarineResponseContract,
  type MarineConditionsAgentAssessment,
  type EarthObservationRecordContract,
} from '../../services/api';
import './MarineConditionsPage.css';

interface ParameterCardData {
  title: string;
  value: string;
  unit: string;
  status: 'OBSERVED' | 'FORECAST' | 'CALCULATED' | 'UNAVAILABLE';
  freshness: 'FRESH' | 'RECENT' | 'UNAVAILABLE';
  source: string;
  trend: 'steady' | 'rising' | 'falling';
  trendText: string;
  description: string;
}

const SECTOR_COORDINATES: Record<string, { lat: number; lon: number; label: string }> = {
  'Visakhapatnam': { lat: 17.6868, lon: 83.2185, label: 'Visakhapatnam' },
  'Kakinada Coast': { lat: 16.9891, lon: 82.2475, label: 'Kakinada Coast' },
  'Machilipatnam': { lat: 16.1875, lon: 81.1389, label: 'Machilipatnam' },
  'Gopalpur Haven': { lat: 19.3000, lon: 84.9700, label: 'Gopalpur Haven' },
  'Paradip Roadstead': { lat: 20.3167, lon: 86.6167, label: 'Paradip Roadstead' },
  'Chennai Harbour': { lat: 13.0827, lon: 80.2707, label: 'Chennai Harbour' },
  'Kochi Channel': { lat: 9.9312, lon: 76.2673, label: 'Kochi Channel' },
  'Mumbai High': { lat: 18.9400, lon: 72.8350, label: 'Mumbai High' },
};

export const MarineConditionsPage: React.FC = () => {
  const { selectedLocation, activeValidation, validateAndSetCoordinates } = useLocationContext();
  const [selectedSector, setSelectedSector] = useState<string>(selectedLocation.city || selectedLocation.name || 'Visakhapatnam');

  const [dynamicData, setDynamicData] = useState<DynamicMarineConditionsData | null>(null);
  const [intelligenceData, setIntelligenceData] = useState<MultiSourceMarineResponseContract | null>(null);
  const [agentAssessment, setAgentAssessment] = useState<MarineConditionsAgentAssessment | null>(null);
  const [earthObsData, setEarthObsData] = useState<EarthObservationRecordContract | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    if (selectedLocation?.city || selectedLocation?.name) {
      setSelectedSector(selectedLocation.city || selectedLocation.name);
    }
  }, [selectedLocation.city, selectedLocation.name]);

  const activeCoords = useMemo(() => {
    const preset = SECTOR_COORDINATES[selectedSector];
    if (preset && selectedLocation.city !== selectedSector && selectedLocation.name !== selectedSector) {
      return { lat: preset.lat, lon: preset.lon, name: preset.label };
    }
    return {
      lat: activeValidation.latitude ?? selectedLocation.lat ?? 17.6868,
      lon: activeValidation.longitude ?? selectedLocation.lon ?? 83.2185,
      name: selectedLocation.name || selectedLocation.city || selectedSector,
    };
  }, [selectedSector, selectedLocation, activeValidation]);

  useEffect(() => {
    let isMounted = true;
    setIsLoading(true);
    setErrorMsg(null);

    async function loadMarineData() {
      try {
        const [dynRes, intelRes, agentRes, eoRes] = await Promise.allSettled([
          fetchDynamicMarineConditions(activeCoords.lat, activeCoords.lon, activeCoords.name),
          fetchMarineIntelligence(activeCoords.lat, activeCoords.lon, activeCoords.name),
          assessMarineConditionsAgent({ latitude: activeCoords.lat, longitude: activeCoords.lon }),
          fetchEarthObservations(activeCoords.lat, activeCoords.lon),
        ]);

        if (!isMounted) return;

        if (dynRes.status === 'fulfilled') {
          setDynamicData(dynRes.value);
        } else {
          setDynamicData(null);
          setErrorMsg(dynRes.reason?.message || 'Unable to load marine telemetry from backend.');
        }

        if (intelRes.status === 'fulfilled') {
          setIntelligenceData(intelRes.value);
        } else {
          setIntelligenceData(null);
        }

        if (agentRes.status === 'fulfilled') {
          setAgentAssessment(agentRes.value);
        } else {
          setAgentAssessment(null);
        }

        if (eoRes.status === 'fulfilled') {
          setEarthObsData(eoRes.value);
        } else {
          setEarthObsData(null);
        }
      } catch (err: any) {
        if (isMounted) {
          setErrorMsg(err?.message || 'Failed to fetch marine conditions.');
        }
      } finally {
        if (isMounted) {
          setIsLoading(false);
        }
      }
    }

    loadMarineData();

    return () => {
      isMounted = false;
    };
  }, [activeCoords.lat, activeCoords.lon, activeCoords.name]);

  const handleSectorSelect = (sec: string) => {
    setSelectedSector(sec);
    const preset = SECTOR_COORDINATES[sec];
    if (preset) {
      validateAndSetCoordinates(preset.lat, preset.lon, preset.label);
    }
  };

  const sectors = Object.keys(SECTOR_COORDINATES);

  const isInland =
    dynamicData?.availability_status === 'INLAND_BLOCKED' ||
    activeValidation?.status === 'INLAND' ||
    (!activeValidation?.is_coastal && !activeValidation?.is_marine && Boolean(selectedLocation?.name));

  // Extract normalized records helper
  const getIntelRecord = (paramName: string) => {
    return intelligenceData?.records?.find((r) => r.parameter === paramName) || null;
  };

  const parameters = useMemo<ParameterCardData[]>(() => {
    if (isInland) {
      return [
        {
          title: 'Significant Wave Height (Hs)',
          value: 'UNAVAILABLE',
          unit: 'Inland Sector',
          status: 'UNAVAILABLE',
          freshness: 'UNAVAILABLE',
          source: 'PostGIS Coastal Validator',
          trend: 'steady',
          trendText: 'Inland coordinates blocked',
          description: dynamicData?.message || 'Marine wave height is not applicable to inland coordinates.',
        },
        {
          title: 'Peak Wave Period (Tp)',
          value: 'UNAVAILABLE',
          unit: 'Inland Sector',
          status: 'UNAVAILABLE',
          freshness: 'UNAVAILABLE',
          source: 'PostGIS Coastal Validator',
          trend: 'steady',
          trendText: 'Inland coordinates blocked',
          description: 'Wave period telemetry requires coastal or offshore marine coordinates.',
        },
        {
          title: 'Surface Ocean Current',
          value: 'UNAVAILABLE',
          unit: 'Inland Sector',
          status: 'UNAVAILABLE',
          freshness: 'UNAVAILABLE',
          source: 'PostGIS Coastal Validator',
          trend: 'steady',
          trendText: 'Inland coordinates blocked',
          description: 'Ocean surface current vectors are not available for inland locations.',
        },
        {
          title: 'Sea Surface Temp (SST)',
          value: 'UNAVAILABLE',
          unit: 'Inland Sector',
          status: 'UNAVAILABLE',
          freshness: 'UNAVAILABLE',
          source: 'PostGIS Coastal Validator',
          trend: 'steady',
          trendText: 'Inland coordinates blocked',
          description: 'Sea surface temperature radiometry applies only to marine waters.',
        },
      ];
    }

    const waveH = dynamicData?.wave_height_m ?? agentAssessment?.conditions?.wave_height_m ?? null;
    const waveP = dynamicData?.wave_period_s ?? agentAssessment?.conditions?.wave_period_s ?? null;
    const waveDir = dynamicData?.wave_direction_deg ?? agentAssessment?.conditions?.wave_direction_deg ?? null;
    const swellH = dynamicData?.swell_height_m ?? agentAssessment?.conditions?.swell_wave_height_m ?? null;
    const swellP = agentAssessment?.conditions?.swell_wave_period_s ?? null;
    const swellDir = agentAssessment?.conditions?.swell_wave_direction_deg ?? null;
    const windWaveH = dynamicData?.wind_wave_height_m ?? agentAssessment?.conditions?.wind_wave_height_m ?? null;
    const windKmh = dynamicData?.wind_speed_kmh ?? null;
    const windKts = dynamicData?.wind_speed_kts ?? (windKmh !== null ? Number((windKmh * 0.539957).toFixed(1)) : null);
    const windDirDeg = dynamicData?.wind_direction_deg ?? null;
    const windCard = dynamicData?.wind_direction_cardinal || 'N/A';
    const currKmh = dynamicData?.ocean_current_velocity_kmh ?? agentAssessment?.conditions?.ocean_current_velocity_kmh ?? null;
    const currKts = dynamicData?.ocean_current_speed_kts ?? (currKmh !== null ? Number((currKmh * 0.539957).toFixed(2)) : null);
    const currDir = dynamicData?.ocean_current_direction_deg ?? agentAssessment?.conditions?.ocean_current_direction_deg ?? null;
    const sst = dynamicData?.sea_surface_temperature_c ?? agentAssessment?.conditions?.sea_surface_temperature_c ?? null;
    const visKm = dynamicData?.visibility_km ?? null;
    const pressureRec = getIntelRecord('surface_pressure') || getIntelRecord('pressure_msl');
    const chlRec = getIntelRecord('chlorophyll_a');
    const salinityRec = getIntelRecord('salinity');

    const chlVal =
      chlRec?.value !== null && chlRec?.value !== undefined
        ? chlRec.value
        : dynamicData?.chlorophyll_a_mg_m3 !== null && dynamicData?.chlorophyll_a_mg_m3 !== undefined
        ? dynamicData.chlorophyll_a_mg_m3
        : earthObsData?.measurements?.chlorophyll_a_mg_m3 !== null && earthObsData?.measurements?.chlorophyll_a_mg_m3 !== undefined
        ? earthObsData.measurements.chlorophyll_a_mg_m3
        : null;

    const chlUnit = chlRec?.unit || 'mg/m³';
    const chlSource =
      chlRec?.source ||
      (earthObsData?.source ? `${earthObsData.source}` : 'Copernicus Marine / Sentinel-3 EO');
    const chlQuality =
      chlRec?.quality_status ||
      earthObsData?.quality_flag ||
      (dynamicData?.ocean_colour ? `${dynamicData.ocean_colour}` : 'Satellite Ocean Colour');

    const baseSource = dynamicData?.source || intelligenceData?.primary_source || agentAssessment?.conditions?.source || 'Open-Meteo Marine & INCOIS';
    const baseFreshness: 'FRESH' | 'RECENT' | 'UNAVAILABLE' =
      dynamicData?.availability_status === 'AVAILABLE' ? 'FRESH' : 'UNAVAILABLE';
    const observedTimeStr = dynamicData?.retrieved_at
      ? new Date(dynamicData.retrieved_at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
      : 'Live Sync';

    // Derived wave steepness only if both waveH and waveP exist from backend
    const steepness =
      waveH !== null && waveP !== null && waveP > 0
        ? (waveH / (1.56 * waveP * waveP)).toFixed(4)
        : null;

    return [
      {
        title: 'Significant Wave Height (Hs)',
        value: waveH !== null ? `${waveH}` : 'UNAVAILABLE',
        unit: waveH !== null ? 'meters' : 'No sensor data',
        status: waveH !== null ? 'OBSERVED' : 'UNAVAILABLE',
        freshness: waveH !== null ? baseFreshness : 'UNAVAILABLE',
        source: waveH !== null ? baseSource : 'Unavailable',
        trend: 'steady',
        trendText: waveH !== null ? `Sea State: ${dynamicData?.sea_state || agentAssessment?.sea_state || 'Moderate'}` : 'Telemetry unavailable',
        description:
          waveH !== null
            ? agentAssessment?.recommendation || `Observed significant wave height (${waveH}m) at ${observedTimeStr}.`
            : 'Significant wave height sensor data is currently unavailable for this coordinate.',
      },
      {
        title: 'Peak Wave Period (Tp)',
        value: waveP !== null ? `${waveP}` : 'UNAVAILABLE',
        unit: waveP !== null ? 'seconds' : 'No sensor data',
        status: waveP !== null ? 'OBSERVED' : 'UNAVAILABLE',
        freshness: waveP !== null ? baseFreshness : 'UNAVAILABLE',
        source: waveP !== null ? baseSource : 'Unavailable',
        trend: 'steady',
        trendText: waveDir !== null ? `Wave Direction: ${Math.round(waveDir)}°` : 'Direction N/A',
        description:
          waveP !== null
            ? `Dominant wave period of ${waveP}s arriving from ${waveDir !== null ? `${Math.round(waveDir)}°` : 'offshore'}.`
            : 'Peak wave period telemetry is currently unavailable from the marine provider.',
      },
      {
        title: 'Primary Swell Height & Period',
        value: swellH !== null ? `${swellH}` : 'UNAVAILABLE',
        unit: swellH !== null ? `m ${swellP !== null ? `(${swellP}s)` : ''}` : 'No sensor data',
        status: swellH !== null ? 'OBSERVED' : 'UNAVAILABLE',
        freshness: swellH !== null ? baseFreshness : 'UNAVAILABLE',
        source: swellH !== null ? baseSource : 'Unavailable',
        trend: 'steady',
        trendText: swellDir !== null ? `Swell Bearing: ${Math.round(swellDir)}°` : 'Swell train telemetry',
        description:
          swellH !== null
            ? `Long-period swell wave height of ${swellH}m${windWaveH !== null ? ` (local wind-wave: ${windWaveH}m)` : ''}.`
            : 'Swell wave partition data is not reported for this coordinate.',
      },
      {
        title: 'Surface Ocean Current',
        value: currKmh !== null ? `${currKmh}` : 'UNAVAILABLE',
        unit: currKmh !== null ? `km/h (${currKts ?? '--'} kts)` : 'No sensor data',
        status: currKmh !== null ? 'OBSERVED' : 'UNAVAILABLE',
        freshness: currKmh !== null ? baseFreshness : 'UNAVAILABLE',
        source: currKmh !== null ? baseSource : 'Unavailable',
        trend: 'steady',
        trendText: currDir !== null ? `Drift Bearing: ${Math.round(currDir)}°` : 'Current vector',
        description:
          currKmh !== null
            ? `Surface ocean current velocity of ${currKmh} km/h (${currKts} kts)${currDir !== null ? ` toward ${Math.round(currDir)}°` : ''}.`
            : 'Surface ocean current velocity is unavailable for this sector.',
      },
      {
        title: 'Sea Surface Temp (SST)',
        value: sst !== null ? `${sst}` : 'UNAVAILABLE',
        unit: sst !== null ? '°C' : 'No sensor data',
        status: sst !== null ? 'OBSERVED' : 'UNAVAILABLE',
        freshness: sst !== null ? baseFreshness : 'UNAVAILABLE',
        source: sst !== null ? baseSource : 'Unavailable',
        trend: 'steady',
        trendText: sst !== null ? `Observed @ ${observedTimeStr}` : 'No SST reading',
        description:
          sst !== null
            ? `Real-time sea surface thermal measurement of ${sst}°C for ${activeCoords.name}.`
            : 'Sea surface temperature telemetry is unavailable for this coordinate.',
      },
      {
        title: 'Sustained Wind Speed & Direction',
        value: windKts !== null ? `${windKts}` : 'UNAVAILABLE',
        unit: windKts !== null ? `knots (${windKmh} km/h)` : 'No sensor data',
        status: windKts !== null ? 'OBSERVED' : 'UNAVAILABLE',
        freshness: windKts !== null ? baseFreshness : 'UNAVAILABLE',
        source: windKts !== null ? baseSource : 'Unavailable',
        trend: 'steady',
        trendText: windDirDeg !== null ? `Direction: ${windCard} (${Math.round(windDirDeg)}°)` : `Direction: ${windCard}`,
        description:
          windKts !== null
            ? `Surface marine wind of ${windKts} knots (${windKmh} km/h) from ${windCard}.`
            : 'Surface wind speed telemetry is currently unavailable from the atmospheric provider.',
      },
      {
        title: 'Coastal Visibility',
        value: visKm !== null ? `${visKm}` : 'UNAVAILABLE',
        unit: visKm !== null ? 'kilometers' : 'No sensor data',
        status: visKm !== null ? 'OBSERVED' : 'UNAVAILABLE',
        freshness: visKm !== null ? baseFreshness : 'UNAVAILABLE',
        source: visKm !== null ? baseSource : 'Unavailable',
        trend: 'steady',
        trendText: visKm !== null ? (visKm >= 8 ? 'Clear optical horizon' : 'Reduced visibility') : 'No visibility sensor',
        description:
          visKm !== null
            ? `Atmospheric marine visibility measured at ${visKm} km.`
            : 'Visibility telemetry is not reported by the active coastal station.',
      },
      {
        title: 'Wave Steepness Ratio',
        value: steepness !== null ? `${steepness}` : 'UNAVAILABLE',
        unit: steepness !== null ? 'H / λ ratio' : 'Requires Hs & Tp',
        status: steepness !== null ? 'CALCULATED' : 'UNAVAILABLE',
        freshness: steepness !== null ? baseFreshness : 'UNAVAILABLE',
        source: steepness !== null ? 'OCEANIS Hydrodynamic Engine' : 'Unavailable',
        trend: 'steady',
        trendText: steepness !== null ? `Risk Level: ${dynamicData?.risk_level || agentAssessment?.risk_level || 'LOW'}` : 'Insufficient wave period data',
        description:
          steepness !== null
            ? `Calculated deep-water wave steepness from Hs (${waveH}m) and Tp (${waveP}s).`
            : 'Wave steepness cannot be computed without both wave height and wave period.',
      },
      {
        title: 'Bio-Optical Chlorophyll-a',
        value: chlVal !== null && chlVal !== undefined ? `${chlVal}` : 'UNAVAILABLE',
        unit: chlVal !== null && chlVal !== undefined ? chlUnit : 'mg/m³',
        status: chlVal !== null && chlVal !== undefined ? 'OBSERVED' : 'UNAVAILABLE',
        freshness: chlVal !== null && chlVal !== undefined ? 'FRESH' : 'UNAVAILABLE',
        source: chlVal !== null && chlVal !== undefined ? chlSource : 'Copernicus Marine / Sentinel-3 EO',
        trend: 'steady',
        trendText: chlVal !== null && chlVal !== undefined ? chlQuality : 'Optical Sensor Gap',
        description:
          chlVal !== null && chlVal !== undefined
            ? `Remotely sensed surface chlorophyll-a concentration (${chlVal} ${chlUnit}) via Sentinel-3 / Copernicus bio-optical sensors.`
            : 'Bio-optical chlorophyll-a telemetry is currently unavailable for these coordinates (optical sensor gap or atmospheric cloud attenuation).',
      },
      {
        title: 'Barometric Pressure',
        value: pressureRec?.value !== null && pressureRec?.value !== undefined ? `${pressureRec.value}` : 'UNAVAILABLE',
        unit: pressureRec?.value !== null && pressureRec?.value !== undefined ? pressureRec.unit || 'hPa' : 'No sensor feed',
        status: pressureRec?.value !== null && pressureRec?.value !== undefined ? 'OBSERVED' : 'UNAVAILABLE',
        freshness: pressureRec?.value !== null && pressureRec?.value !== undefined ? 'FRESH' : 'UNAVAILABLE',
        source: pressureRec?.source || 'Unavailable (No Barometer Feed)',
        trend: 'steady',
        trendText: 'Unavailable in current feed',
        description: 'Barometric pressure is not provided by the active marine wave endpoint for this coordinate.',
      },
      {
        title: 'Sea Surface Salinity',
        value: salinityRec?.value !== null && salinityRec?.value !== undefined ? `${salinityRec.value}` : 'UNAVAILABLE',
        unit: salinityRec?.value !== null && salinityRec?.value !== undefined ? salinityRec.unit || 'PSU' : 'No in-situ conductivity sensor',
        status: salinityRec?.value !== null && salinityRec?.value !== undefined ? 'OBSERVED' : 'UNAVAILABLE',
        freshness: salinityRec?.value !== null && salinityRec?.value !== undefined ? 'FRESH' : 'UNAVAILABLE',
        source: salinityRec?.source || 'Unavailable (Argo Float Not Co-located)',
        trend: 'steady',
        trendText: salinityRec?.value !== null && salinityRec?.value !== undefined ? 'Validated PSU' : 'No live PSU telemetry',
        description:
          salinityRec?.value !== null && salinityRec?.value !== undefined
            ? `Practical salinity unit measurement of ${salinityRec.value} PSU.`
            : 'Real-time sea surface salinity (PSU) is not available at this coordinate; no fake value is displayed.',
      },
      {
        title: 'Astronomical Tide Gauge',
        value: 'UNAVAILABLE',
        unit: 'No local tide gauge stream',
        status: 'UNAVAILABLE',
        freshness: 'UNAVAILABLE',
        source: 'Unavailable (Tide Gauge Offline)',
        trend: 'steady',
        trendText: 'No live chart datum feed',
        description: 'Live tide gauge chart datum elevation is not connected for this coordinate; no synthetic tide height is shown.',
      },
    ];
  }, [isInland, dynamicData, intelligenceData, agentAssessment, activeCoords.name]);

  const availableCount = parameters.filter((p) => p.status !== 'UNAVAILABLE').length;

  return (
    <div className="ocean-page-container">
      {/* Header Banner */}
      <header className="page-header-banner">
        <div className="page-header-main">
          <div className="page-breadcrumbs">
            <Link to="/" className="page-breadcrumb-crumb">Home</Link>
            <span className="page-breadcrumb-sep">/</span>
            <span className="page-breadcrumb-current">Marine Conditions</span>
          </div>
          <h1 className="page-title">
            Physical & Atmospheric Marine Conditions
            <span className="page-title-badge badge-live">
              {isLoading ? 'Syncing Telemetry...' : `${availableCount} Live Parameters`}
            </span>
          </h1>
          <p className="page-subtitle">
            Real-time oceanographic and atmospheric telemetry from {dynamicData?.source || 'Open-Meteo Marine, INCOIS & Copernicus'} for <strong>{activeCoords.name}</strong> ({activeCoords.lat.toFixed(4)}°N, {activeCoords.lon.toFixed(4)}°E).
          </p>
        </div>
        <div className="page-header-actions">
          <Link to="/what-if" className="btn-page-action secondary">
            <span>Forecast Drift</span>
          </Link>
          <Link to="/ask-oceanis" className="btn-page-action primary">
            <span>Query Marine Agent</span>
          </Link>
        </div>
      </header>

      {/* Sector Switcher Strip */}
      <div className="sector-filter-bar">
        <span className="sector-label">Select Sector:</span>
        <div className="sector-pill-list">
          {sectors.map((sec) => (
            <button
              key={sec}
              type="button"
              className={`sector-pill-btn ${selectedSector === sec ? 'active' : ''}`}
              onClick={() => handleSectorSelect(sec)}
            >
              {sec}
            </button>
          ))}
        </div>
      </div>

      {errorMsg && (
        <div className="ocean-card" style={{ borderLeft: '4px solid #dc2626', marginBottom: '1rem', padding: '1rem' }}>
          <strong>Telemetry Error:</strong> {errorMsg}
        </div>
      )}

      {/* Live Marine Conditions Agent Summary Card */}
      <div className="ocean-card forecast-timeline-card">
        <div className="card-top-header">
          <div>
            <h3>Marine Conditions Intelligence Agent Assessment — {activeCoords.name}</h3>
            <span className="timeline-sector-name">
              Coordinates: {activeCoords.lat.toFixed(4)}° N, {activeCoords.lon.toFixed(4)}° E •{' '}
              Freshness: <strong>{dynamicData?.freshness || agentAssessment?.data_freshness || 'LIVE'}</strong> •{' '}
              Timestamp: <strong>{dynamicData?.retrieved_at ? new Date(dynamicData.retrieved_at).toLocaleString() : 'Current'}</strong>
            </span>
          </div>
          <span className="badge-source">{dynamicData?.source || 'Open-Meteo Marine / INCOIS'}</span>
        </div>

        <div className="timeline-slider-wrapper" style={{ marginBottom: '0.75rem' }}>
          <div className="slider-header">
            <span>
              Sea State: <strong>{dynamicData?.sea_state || agentAssessment?.sea_state || 'UNAVAILABLE'}</strong> •{' '}
              Risk Level: <strong>{dynamicData?.risk_level || agentAssessment?.risk_level || 'UNKNOWN'}</strong> •{' '}
              Safety Status: <strong>{dynamicData?.safety_status || 'EVALUATED'}</strong> •{' '}
              Agent Confidence: <strong>{agentAssessment ? `${Math.round(agentAssessment.confidence * 100)}%` : 'N/A'}</strong>
            </span>
            <span className="slider-hint">
              {agentAssessment?.recommendation || dynamicData?.message || 'Real-time physical telemetry evaluation'}
            </span>
          </div>
          {agentAssessment?.explanation && (
            <p style={{ marginTop: '0.5rem', fontSize: '0.9rem', color: '#475569' }}>
              {agentAssessment.explanation}
            </p>
          )}
        </div>

        {/* Multi-Source Provider Provenance Strip */}
        <div className="hourly-forecast-grid">
          {(agentAssessment?.evidence && agentAssessment.evidence.length > 0
            ? agentAssessment.evidence.slice(0, 6)
            : []).map((ev, idx) => (
            <div key={`${ev.factor}-${idx}`} className="hourly-card">
              <span className="hf-hour">{ev.factor.replace(/_/g, ' ').toUpperCase()}</span>
              <div className="hf-metrics">
                <div className="hf-val-row">
                  <span className="hf-label">Value:</span>
                  <strong className="hf-val">
                    {ev.value !== null && ev.value !== undefined ? `${ev.value} ${ev.unit || ''}` : 'Unavailable'}
                  </strong>
                </div>
                <div className="hf-val-row">
                  <span className="hf-label">Quality:</span>
                  <strong className="hf-val">{ev.quality}</strong>
                </div>
                <div className="hf-val-row">
                  <span className="hf-label">Freshness:</span>
                  <strong className="hf-val">{ev.freshness}</strong>
                </div>
              </div>
              <span className="hf-state-badge">{ev.severity}</span>
            </div>
          ))}
        </div>
      </div>

      {/* 12-Parameter Grid */}
      <div className="marine-params-grid">
        {parameters.map((param) => (
          <div key={param.title} className="ocean-card param-metric-card">
            <div className="param-header">
              <span className="param-title">{param.title}</span>
              <div className="param-badges">
                <span className={`badge-status status-${param.status.toLowerCase()}`}>
                  {param.status}
                </span>
                <span className="badge-freshness">
                  {param.freshness}
                </span>
              </div>
            </div>

            <div className="param-body">
              <div className="param-value-box">
                <span className="param-num">{param.value}</span>
                <span className="param-unit">{param.unit}</span>
              </div>
              <div className="param-trend-box">
                <span className={`trend-tag trend-${param.trend}`}>
                  {param.trend === 'rising' ? '▲' : param.trend === 'falling' ? '▼' : '●'} {param.trendText}
                </span>
              </div>
            </div>

            <p className="param-description">{param.description}</p>

            <div className="param-footer">
              <span className="param-source">Source: <strong>{param.source}</strong></span>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
};

export default MarineConditionsPage;
