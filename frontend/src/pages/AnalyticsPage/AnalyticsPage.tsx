import React, { useState, useEffect } from 'react';
import { Link } from 'react-router-dom';
import { useLocationContext } from '../../context/LocationContext';
import {
  fetchSystemStatus,
  fetchProviderHealth,
  fetchRegisteredDataSources,
  getOrchestratorDecision,
  type SystemHealthStatus,
  type ProviderHealthContract,
  type DataSourceContract,
  type FinalDecisionObjectContract,
  type AgentResultContract
} from '../../services/api';
import './AnalyticsPage.css';

export const AnalyticsPage: React.FC = () => {
  const { selectedLocation, activeValidation } = useLocationContext();

  const [sysStatus, setSysStatus] = useState<SystemHealthStatus | null>(null);
  const [providerHealth, setProviderHealth] = useState<ProviderHealthContract[]>([]);
  const [dataSources, setDataSources] = useState<DataSourceContract[]>([]);
  const [liveDecision, setLiveDecision] = useState<FinalDecisionObjectContract | null>(null);
  const [orchestratorLatencyMs, setOrchestratorLatencyMs] = useState<number | null>(null);
  const [loading, setLoading] = useState<boolean>(true);

  const lat = activeValidation?.latitude ?? selectedLocation?.lat ?? 17.6868;
  const lon = activeValidation?.longitude ?? selectedLocation?.lon ?? 83.2185;
  const locName = selectedLocation?.name || 'Visakhapatnam';

  useEffect(() => {
    let mounted = true;
    const loadTelemetry = async () => {
      setLoading(true);
      const t0 = performance.now();
      const [statusRes, healthRes, sourcesRes, decisionRes] = await Promise.all([
        fetchSystemStatus().catch(() => null),
        fetchProviderHealth().catch(() => []),
        fetchRegisteredDataSources().catch(() => []),
        getOrchestratorDecision(
          `Provide operational telemetry summary for ${locName}`,
          lat,
          lon
        ).catch(() => null)
      ]);
      const elapsed = Math.round(performance.now() - t0);
      if (mounted) {
        setSysStatus(statusRes);
        setProviderHealth(Array.isArray(healthRes) ? healthRes : []);
        setDataSources(Array.isArray(sourcesRes) ? sourcesRes : []);
        setLiveDecision(decisionRes);
        setOrchestratorLatencyMs(decisionRes ? elapsed : null);
        setLoading(false);
      }
    };
    loadTelemetry();
    return () => {
      mounted = false;
    };
  }, [lat, lon, locName]);

  const activeProvidersCount = providerHealth.filter((p) => p.enabled).length;
  const totalProvidersCount = providerHealth.length;

  const agentOutputs: AgentResultContract[] = liveDecision?.agents_consulted || [];

  return (
    <div className="ocean-page-container">
      {/* Header Banner */}
      <header className="page-header-banner">
        <div className="page-header-main">
          <div className="page-breadcrumbs">
            <Link to="/" className="page-breadcrumb-crumb">Home</Link>
            <span className="page-breadcrumb-sep">/</span>
            <span className="page-breadcrumb-current">Analytics</span>
          </div>
          <h1 className="page-title">
            Marine Analytics & Telemetry Performance
            <span className="page-title-badge badge-live">
              {loading ? 'Benchmarking...' : sysStatus?.status === 'ok' || sysStatus?.status === 'operational' ? 'Live Telemetry' : 'Degraded'}
            </span>
          </h1>
          <p className="page-subtitle">
            Live multi-agent execution confidence, measured orchestrator round-trip latency, registered data sources, and provider health for {locName} ({lat.toFixed(4)}°N, {lon.toFixed(4)}°E).
          </p>
        </div>
        <div className="page-header-actions">
          <Link to="/reports" className="btn-page-action secondary">
            <span>Export Analytics</span>
          </Link>
          <Link to="/ask-oceanis" className="btn-page-action primary">
            <span>Query Assistant</span>
          </Link>
        </div>
      </header>

      {/* Top Stat KPI Cards */}
      <div className="analytics-kpi-grid">
        <div className="ocean-card kpi-card">
          <span className="kpi-label">24h Historical Query Counter</span>
          <strong className="kpi-val" style={{ fontSize: '1.15rem' }}>UNAVAILABLE</strong>
          <span className="kpi-sub">Historical query volume persistence not enabled in backend</span>
        </div>

        <div className="ocean-card kpi-card">
          <span className="kpi-label">Measured Multi-Agent Latency</span>
          <strong className="kpi-val">
            {loading ? '...' : orchestratorLatencyMs !== null ? `${orchestratorLatencyMs} ms` : 'UNAVAILABLE'}
          </strong>
          <span className="kpi-sub text-success">
            Live round-trip to /api/v1/orchestrator/decision
          </span>
        </div>

        <div className="ocean-card kpi-card">
          <span className="kpi-label">Registered Data Sources</span>
          <strong className="kpi-val">{loading ? '...' : dataSources.length}</strong>
          <span className="kpi-sub">
            {activeProvidersCount}/{totalProvidersCount} live providers enabled
          </span>
        </div>

        <div className="ocean-card kpi-card">
          <span className="kpi-label">Active Sector Decision Status</span>
          <strong className="kpi-val" style={{ fontSize: '1.35rem' }}>
            {loading ? '...' : liveDecision?.decision || 'UNAVAILABLE'}
          </strong>
          <span className="kpi-sub text-success">
            Safety: {liveDecision?.safety_status || 'N/A'} ({liveDecision ? `${Math.round(liveDecision.confidence * 100)}% conf` : 'N/A'})
          </span>
        </div>
      </div>

      {/* Analytics Main Breakdown Grid */}
      <div className="analytics-charts-grid">
        {/* Live Agent Confidence Breakdown Card */}
        <div className="ocean-card analytics-chart-card">
          <div className="card-top-header">
            <h3>Live Domain Agent Confidence & Evidence Distribution</h3>
            <span className="badge-source">POST /api/v1/orchestrator/decision</span>
          </div>
          {loading ? (
            <p style={{ padding: '1rem', color: '#64748B' }}>Running live multi-agent benchmark for {locName}...</p>
          ) : agentOutputs.length === 0 ? (
            <p style={{ padding: '1rem', color: '#64748B' }}>No live agent outputs returned from orchestrator.</p>
          ) : (
            <div className="bar-breakdown-list">
              {agentOutputs.map((ag: AgentResultContract) => {
                const confPct = Math.round((ag.confidence ?? 0) * 100);
                const barColor =
                  ag.status === 'success'
                    ? '#16A34A'
                    : ag.status === 'partial'
                    ? '#D97706'
                    : '#DC2626';
                return (
                  <div key={ag.agent_name} className="chart-bar-item">
                    <div className="chart-bar-labels">
                      <span className="bar-name">
                        {ag.agent_name.replace(/_/g, ' ').toUpperCase()} ({ag.status.toUpperCase()})
                      </span>
                      <strong className="bar-val">
                        {confPct}% conf ({ag.evidence?.length || 0} evidence items)
                      </strong>
                    </div>
                    <div className="chart-bar-track">
                      <div
                        className="chart-bar-fill"
                        style={{ width: `${Math.max(5, Math.min(100, confPct))}%`, background: barColor }}
                      />
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>

        {/* Registered Data Sources & Provider Telemetry Card */}
        <div className="ocean-card analytics-chart-card">
          <div className="card-top-header">
            <h3>Registered Data Sources & Provider Reachability</h3>
            <span className="badge-provenance">GET /api/v1/data-sources</span>
          </div>
          <div className="decisions-breakdown-list">
            {dataSources.length === 0 ? (
              <p style={{ padding: '1rem', color: '#64748B' }}>
                {loading ? 'Loading registered data sources...' : 'No registered data sources returned.'}
              </p>
            ) : (
              dataSources.map((src) => {
                const isActive = src.is_active;
                return (
                  <div key={src.id} className="decision-bar-item">
                    <div className="chart-bar-labels">
                      <span className="bar-name">
                        {src.name} ({src.provider})
                      </span>
                      <strong className="bar-val">{isActive ? 'ACTIVE' : 'INACTIVE'}</strong>
                    </div>
                    <div className="chart-bar-track">
                      <div
                        className="chart-bar-fill"
                        style={{
                          width: isActive ? '100%' : '40%',
                          background: isActive ? '#0284C7' : '#94A3B8'
                        }}
                      />
                    </div>
                  </div>
                );
              })
            )}
          </div>

          <div className="language-dist-box">
            <span className="lang-dist-title">System Services Telemetry (GET /api/v1/system/status):</span>
            <div className="lang-pills-row">
              <span className="lang-pill">
                Status: <strong>{sysStatus?.status || 'N/A'}</strong>
              </span>
              <span className="lang-pill">
                Database: <strong>{sysStatus?.database || 'N/A'}</strong>
              </span>
              <span className="lang-pill">
                PostGIS: <strong>{sysStatus?.postgis || 'N/A'}</strong>
              </span>
              <span className="lang-pill">
                Consulted Agents: <strong>{liveDecision?.agents_consulted_count ?? agentOutputs.length}</strong>
              </span>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};

export default AnalyticsPage;
