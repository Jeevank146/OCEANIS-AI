import React, { useState, useEffect, useMemo } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useLocationContext } from '../../context/LocationContext';
import { useLanguage } from '../../context/LanguageContext';
import {
  getOrchestratorDecision,
  type AgentResultContract,
} from '../../services/api';
import './AgentsPage.css';

// Photographic Image Assets for 6 Domain Agents
import imgFishing from '../../assets/images/hero_coastal_fishing.jpg';
import imgMarine from '../../assets/images/hero_ocean_waves.jpg';
import imgEO from '../../assets/images/hero_satellite_earth.jpg';
import imgGeo from '../../assets/images/geospatial_gis_coastline.jpg';
import imgSafety from '../../assets/images/satellite_cyclone_radar.jpg';
import imgOps from '../../assets/images/marine_operations_vessel.jpg';

interface DomainAgentDetail {
  id: string;
  agentKey: string;
  name: string;
  badge: string;
  domain: string;
  route: string;
  icon: string;
  image: string;
  capabilities: string[];
  dataSources: string[];
  sampleQuery: string;
  description: string;
  liveResult?: AgentResultContract | null;
}

export const AgentsPage: React.FC = () => {
  const navigate = useNavigate();
  const { selectedLocation, activeValidation } = useLocationContext();
  const { t } = useLanguage();

  const [agentResults, setAgentResults] = useState<AgentResultContract[]>([]);
  const [generatedAt, setGeneratedAt] = useState<string>('');
  const [execDurationMs, setExecDurationMs] = useState<number | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const locName = selectedLocation?.city || selectedLocation?.name || activeValidation?.location_name || 'Visakhapatnam';
  const latitude = activeValidation?.latitude ?? selectedLocation?.lat ?? 17.6868;
  const longitude = activeValidation?.longitude ?? selectedLocation?.lon ?? 83.2185;

  useEffect(() => {
    let isMounted = true;
    setIsLoading(true);
    setErrorMsg(null);

    getOrchestratorDecision(
      `Can I go fishing from ${locName} today?`,
      latitude,
      longitude
    )
      .then((res) => {
        if (!isMounted) return;
        setAgentResults(res.agents_consulted || []);
        setExecDurationMs(res.execution_duration_ms ?? null);
        setGeneratedAt(res.generated_at ? new Date(res.generated_at).toLocaleTimeString() : 'Live');
      })
      .catch((err) => {
        if (isMounted) {
          setErrorMsg(err?.message || 'Unable to fetch live agent execution status.');
        }
      })
      .finally(() => {
        if (isMounted) setIsLoading(false);
      });

    return () => {
      isMounted = false;
    };
  }, [locName, latitude, longitude]);

  const findLiveAgent = (keyFragment: string): AgentResultContract | null => {
    return (
      agentResults.find(
        (a) =>
          (a.agent_id || '').toLowerCase().includes(keyFragment.toLowerCase()) ||
          (a.agent_name || '').toLowerCase().includes(keyFragment.toLowerCase())
      ) || null
    );
  };

  const domainAgents = useMemo<DomainAgentDetail[]>(() => {
    return [
      {
        id: 'fishing',
        agentKey: 'fishing',
        name: 'Fishing Intelligence Agent',
        badge: 'BIO-SUITABILITY',
        domain: 'PELAGIC BIOMASS & PFZ',
        route: '/fishing',
        icon: '🐟',
        image: imgFishing,
        capabilities: ['FishingReasoningEngine', 'SST & Chlorophyll Evaluation', 'Vessel Thresholds', 'PFZ Status'],
        dataSources: ['FishingDataCollector', 'Copernicus Chlorophyll-a', 'Open-Meteo Marine & INCOIS'],
        sampleQuery: `Can I go fishing tomorrow from ${locName} and what are the top PFZ coordinates?`,
        description: 'Evaluates biological productivity (SST, Chlorophyll-a, currents) and vessel sea-state thresholds.',
        liveResult: findLiveAgent('fishing'),
      },
      {
        id: 'marine-conditions',
        agentKey: 'marine_conditions',
        name: 'Marine Conditions Agent',
        badge: 'OCEAN DYNAMICS',
        domain: 'WAVES, WINDS & CURRENTS',
        route: '/marine-conditions',
        icon: '🌊',
        image: imgMarine,
        capabilities: ['Significant Wave Height', 'Swell Vectors', 'Wave Period', 'Current Fields'],
        dataSources: ['Open-Meteo Marine', 'INCOIS Buoy Network', 'IMD Coastal Stations'],
        sampleQuery: `What are the wave height and swell conditions near ${locName}?`,
        description: 'Monitors dynamic hydrodynamic parameters, wind-wave coupling, and swell periods.',
        liveResult: findLiveAgent('marine_conditions') || findLiveAgent('marine conditions'),
      },
      {
        id: 'earth-observation',
        agentKey: 'earth_observation',
        name: 'Earth Observation Agent',
        badge: 'REMOTE SENSING',
        domain: 'OPTICAL & THERMAL EO',
        route: '/earth-observation',
        icon: '🛰️',
        image: imgEO,
        capabilities: ['Sentinel-3 Radiometry', 'Chlorophyll-a Retrieval', 'Ocean Colour Class', 'Cloud Cover'],
        dataSources: ['Copernicus Sentinel-3 OLCI/SLSTR', 'EarthObservationService'],
        sampleQuery: `Show recent Sentinel-3 chlorophyll and SST readings for ${locName}`,
        description: 'Integrates satellite optical and thermal observations to classify water masses and productivity.',
        liveResult: findLiveAgent('earth_observation') || findLiveAgent('earth observation'),
      },
      {
        id: 'geospatial',
        agentKey: 'geospatial',
        name: 'Geo-Spatial & Navigation Agent',
        badge: 'GIS & SPATIAL',
        domain: 'POSTGIS TOPOLOGY',
        route: '/navigation',
        icon: '🗺️',
        image: imgGeo,
        capabilities: ['12NM / 200NM Limits', 'PostGIS Containment', 'Refuge Port Proximity', 'Restricted Zones'],
        dataSources: ['PostGIS 3.4 Spatial DB', 'Ports & Zones Registry'],
        sampleQuery: `What are the safe navigation corridors and nearest refuge ports from ${locName}?`,
        description: 'Executes PostGIS spatial topology and geofence checks across restricted, protected, and port layers.',
        liveResult: findLiveAgent('geospatial') || findLiveAgent('navigation'),
      },
      {
        id: 'disaster-safety',
        agentKey: 'disaster',
        name: 'Disaster & Safety Agent',
        badge: 'EARLY WARNING',
        domain: 'CYCLONES & HAZARDS',
        route: '/safety',
        icon: '⚠️',
        image: imgSafety,
        capabilities: ['Cyclone Track Proximity', 'Official Marine Alerts', 'Hazard Polygons', 'Safety Guardrails'],
        dataSources: ['DisasterSafetyService', 'INCOIS Early Warning', 'IMD Cyclone Tracks'],
        sampleQuery: `Are there any active cyclone or high wave alerts active in ${locName}?`,
        description: 'Evaluates active alerts, cyclone tracks, and hazard zones with non-overridable safety guardrails.',
        liveResult: findLiveAgent('disaster') || findLiveAgent('safety'),
      },
      {
        id: 'marine-operations',
        agentKey: 'operations',
        name: 'Marine Operations Agent',
        badge: 'MISSION PLANNING',
        domain: 'VESSEL LOGISTICS',
        route: '/operations',
        icon: '⚓',
        image: imgOps,
        capabilities: ['Geodesic Route Distance', 'Transit Duration', 'Corridor Intersections', 'Safe Harbors'],
        dataSources: ['MarineOperationsService', 'PostGIS Route Engine'],
        sampleQuery: `What is the operational readiness and passage clearance for departing ${locName}?`,
        description: 'Synthesizes route geometry, transit duration, and spatial constraints for planned vessel operations.',
        liveResult: findLiveAgent('operations'),
      },
    ];
  }, [locName, agentResults]);

  const handleLaunchAgent = (query: string) => {
    navigate('/ask', { state: { initialQuery: query } });
  };

  const consultedCount = domainAgents.filter(
    (a) => a.liveResult && (a.liveResult.status === 'success' || a.liveResult.status === 'partial')
  ).length;

  return (
    <div className="ocean-page-container agents-page-root">
      {/* Header Banner */}
      <header className="page-header-banner">
        <div className="page-header-main">
          <div className="page-breadcrumbs">
            <Link to="/" className="page-breadcrumb-crumb">{t('nav.home', 'Home')}</Link>
            <span className="page-breadcrumb-sep">/</span>
            <span className="page-breadcrumb-current">{t('nav.agents', 'Domain Agents')}</span>
          </div>
          <h1 className="page-title">
            {t('agents.title', 'Six Specialized Marine Domain Agents')}
            <span className="page-title-badge badge-agent">
              {isLoading ? 'Executing Agents...' : `${consultedCount}/6 Agents Consulted`}
            </span>
          </h1>
          <p className="page-subtitle">
            Live backend execution status, domain risk, confidence, findings, evidence count, and limitations for <strong>{locName}</strong> ({latitude.toFixed(4)}°N, {longitude.toFixed(4)}°E)
            {execDurationMs != null ? ` • Executed in ${Math.round(execDurationMs)} ms` : ''}.
          </p>
        </div>
        <div className="page-header-actions">
          <div className="coverage-pill">
            📍 {t('agents.operational_coverage', 'Coverage')}: {locName} {generatedAt ? `• ${generatedAt}` : ''}
          </div>
          <Link to="/ask" className="btn-page-action primary">
            <span>{t('nav.ask', 'Ask OCEANIS')}</span>
          </Link>
        </div>
      </header>

      {errorMsg && (
        <div className="ocean-card" style={{ borderLeft: '4px solid #dc2626', marginBottom: '1rem', padding: '1rem' }}>
          <strong>Agent Orchestrator Notice:</strong> {errorMsg}
        </div>
      )}

      {/* Agents Grid */}
      <div className="agents-grid">
        {domainAgents.map((agent) => {
          const live = agent.liveResult;
          const statusStr = live
            ? live.status.toUpperCase()
            : isLoading
            ? 'EVALUATING'
            : 'NOT CONSULTED';
          const rawConf = live?.confidence ?? null;
          const confStr =
            rawConf !== null
              ? `${rawConf <= 1.0 ? Math.round(rawConf * 100) : Math.round(rawConf)}%`
              : 'UNAVAILABLE';
          const evCount = live?.evidence?.length ?? 0;
          const riskStr = live?.risk_level || 'UNAVAILABLE';
          const execTimeStr =
            live?.execution_time_ms != null ? `${Math.round(live.execution_time_ms)} ms` : null;

          return (
            <div key={agent.id} className="ocean-card agent-card">
              <div className="agent-card-header">
                <div className="agent-avatar-box">
                  <span className="agent-avatar-icon">{agent.icon}</span>
                </div>
                <div className="agent-header-titles">
                  <div className="agent-badge-row">
                    <span className="badge-agent">{agent.badge}</span>
                    <span className="badge-provenance">
                      {live?.risk_level ? `RISK: ${riskStr}` : agent.domain}
                    </span>
                  </div>
                  <h3 className="agent-card-title">{agent.name}</h3>
                </div>
                <div className="agent-status-tag">
                  <span
                    className="status-dot-green"
                    style={{
                      background:
                        statusStr === 'SUCCESS'
                          ? '#16a34a'
                          : statusStr === 'PARTIAL'
                          ? '#d97706'
                          : '#94a3b8',
                    }}
                  ></span>
                  <span>{statusStr}</span>
                </div>
              </div>

              <div className="agent-card-image-box">
                <img src={agent.image} alt={agent.name} className="agent-feature-photo" />
                <div className="agent-image-overlay">
                  <span className="agent-latency-tag">
                    Confidence: {confStr} • Evidence: {evCount} items
                    {execTimeStr ? ` • ${execTimeStr}` : ''}
                  </span>
                </div>
              </div>

              <p className="agent-description">
                {live?.summary ? (
                  <>
                    <strong>Live Result ({locName}):</strong> {live.summary}
                  </>
                ) : (
                  <>
                    <strong>Status:</strong> Not consulted for current query. {agent.description}
                  </>
                )}
              </p>

              <div className="agent-details-section">
                {live?.findings && live.findings.length > 0 && (
                  <div className="detail-group">
                    <span className="detail-label">Live Findings:</span>
                    <ul className="data-sources-list">
                      {live.findings.slice(0, 3).map((f, idx) => (
                        <li key={idx}>• {f}</li>
                      ))}
                    </ul>
                  </div>
                )}

                {live?.warnings && live.warnings.length > 0 && (
                  <div className="detail-group">
                    <span className="detail-label">Active Domain Warnings:</span>
                    <ul className="data-sources-list">
                      {live.warnings.slice(0, 2).map((w, idx) => (
                        <li key={idx} style={{ color: '#dc2626' }}>🚨 {w}</li>
                      ))}
                    </ul>
                  </div>
                )}

                {live?.limitations && live.limitations.length > 0 && (
                  <div className="detail-group">
                    <span className="detail-label">Limitations:</span>
                    <ul className="data-sources-list">
                      {live.limitations.slice(0, 2).map((lim, idx) => (
                        <li key={idx} style={{ color: '#d97706' }}>⚠️ {lim}</li>
                      ))}
                    </ul>
                  </div>
                )}

                <div className="detail-group">
                  <span className="detail-label">Core Capabilities:</span>
                  <div className="capabilities-tag-cloud">
                    {agent.capabilities.map((cap, idx) => (
                      <span key={idx} className="cap-tag">{cap}</span>
                    ))}
                  </div>
                </div>
              </div>

              <div className="agent-card-footer">
                <button
                  type="button"
                  className="btn-agent-query"
                  onClick={() => handleLaunchAgent(agent.sampleQuery)}
                  title={`Launch query with ${agent.name}`}
                >
                  <span>Query Agent: "{agent.sampleQuery.slice(0, 45)}..."</span>
                  <svg className="btn-arrow" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                    <line x1="5" y1="12" x2="19" y2="12" />
                    <polyline points="12 5 19 12 12 19" />
                  </svg>
                </button>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
};

export default AgentsPage;
