import React, { useState, useEffect, useMemo } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useLocationContext } from '../../context/LocationContext';
import { useLanguage } from '../../context/LanguageContext';
import {
  fetchDisasterSafetyAssessment,
  assessDisasterSafetyAgent,
  type SafetyAssessmentContract,
} from '../../services/api';
import './DisasterSafetyPage.css';

interface SafetyStreamItem {
  id: string;
  severity: 'WARNING' | 'ALERT' | 'ADVISORY';
  title: string;
  agency: string;
  issuedTime: string;
  validUntil: string;
  affectedArea: string;
  parameters: string;
  actionRequired: string;
}

export const DisasterSafetyPage: React.FC = () => {
  const navigate = useNavigate();
  const { selectedLocation, activeValidation } = useLocationContext();
  const { t } = useLanguage();
  const [activeFilter, setActiveFilter] = useState<'ALL' | 'WARNING' | 'ALERT' | 'ADVISORY'>('ALL');

  const [safetyData, setSafetyData] = useState<SafetyAssessmentContract | null>(null);
  const [agentSafety, setAgentSafety] = useState<any | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const locName = selectedLocation?.city || selectedLocation?.name || activeValidation?.location_name || 'Coastal Waters';
  const latitude = activeValidation?.latitude ?? selectedLocation?.lat ?? 17.6868;
  const longitude = activeValidation?.longitude ?? selectedLocation?.lon ?? 83.2185;
  const isInland = Boolean(
    activeValidation && (activeValidation.status === 'INLAND' || (activeValidation.is_coastal === false && activeValidation.is_marine === false))
  );

  useEffect(() => {
    let isMounted = true;
    setIsLoading(true);
    setErrorMsg(null);

    async function loadSafety() {
      try {
        const [assessRes, agentRes] = await Promise.allSettled([
          fetchDisasterSafetyAssessment(latitude, longitude, 150),
          assessDisasterSafetyAgent({ latitude, longitude, radius_km: 150 }),
        ]);

        if (!isMounted) return;

        if (assessRes.status === 'fulfilled') {
          setSafetyData(assessRes.value);
        } else {
          setSafetyData(null);
        }

        if (agentRes.status === 'fulfilled') {
          setAgentSafety(agentRes.value);
        } else {
          setAgentSafety(null);
        }

        if (assessRes.status === 'rejected' && agentRes.status === 'rejected') {
          setErrorMsg(assessRes.reason?.message || 'Unable to load Disaster & Safety assessment.');
        }
      } catch (err: any) {
        if (isMounted) {
          setErrorMsg(err?.message || 'Failed to load safety assessment.');
        }
      } finally {
        if (isMounted) {
          setIsLoading(false);
        }
      }
    }

    loadSafety();

    return () => {
      isMounted = false;
    };
  }, [latitude, longitude]);

  // Build stream items from real active_alerts, nearby_hazards, and nearby_cyclones
  const alerts = useMemo<SafetyStreamItem[]>(() => {
    const list: SafetyStreamItem[] = [];

    // 1. Official active marine alerts
    (safetyData?.active_alerts || []).forEach((a) => {
      const sevUpper = (a.severity || '').toUpperCase();
      const sev: 'WARNING' | 'ALERT' | 'ADVISORY' =
        sevUpper === 'CRITICAL' || sevUpper === 'WARNING'
          ? 'WARNING'
          : sevUpper === 'CAUTION'
          ? 'ALERT'
          : 'ADVISORY';
      list.push({
        id: a.alert_id || `alert-${a.id}`,
        severity: sev,
        title: a.title,
        agency: `${a.source} (${a.source_category})`,
        issuedTime: a.issued_at ? new Date(a.issued_at).toLocaleString() : 'Active',
        validUntil: a.effective_until ? new Date(a.effective_until).toLocaleString() : 'Until Further Notice',
        affectedArea:
          a.distance_km !== null && a.distance_km !== undefined
            ? `${locName} (${Number(a.distance_km).toFixed(1)} km from alert zone)`
            : locName,
        parameters: `Alert Type: ${a.alert_type} • Status: ${a.status} • Freshness: ${a.freshness}`,
        actionRequired: a.description || agentSafety?.recommendation || 'Exercise heightened maritime vigilance.',
      });
    });

    // 2. Active tropical cyclones within radius
    (safetyData?.nearby_cyclones || []).forEach((c) => {
      list.push({
        id: c.cyclone_id || `cyclone-${c.id}`,
        severity: 'WARNING',
        title: `Tropical Cyclone ${c.name} (${c.classification})`,
        agency: 'IMD Cyclone Warning Division (PostGIS Track)',
        issuedTime: c.observed_at ? new Date(c.observed_at).toLocaleString() : 'Observed',
        validUntil: 'Active System',
        affectedArea: `${c.basin} (${c.latitude.toFixed(2)}°N, ${c.longitude.toFixed(2)}°E) • Distance: ${
          c.distance_km !== null && c.distance_km !== undefined ? `${Number(c.distance_km).toFixed(1)} km` : 'In Basin'
        }`,
        parameters: `Max Wind: ${c.wind_speed_kmh ?? 'N/A'} km/h • Central Pressure: ${c.pressure_hpa ?? 'N/A'} hPa`,
        actionRequired: 'Comply with port storm signals and seek immediate harbor shelter if within gale radius.',
      });
    });

    // 3. Spatial hazard zones within radius
    (safetyData?.nearby_hazards || []).forEach((h) => {
      const sevUpper = (h.severity || '').toUpperCase();
      const sev: 'WARNING' | 'ALERT' | 'ADVISORY' =
        sevUpper === 'CRITICAL' || sevUpper === 'WARNING' ? 'WARNING' : 'ALERT';
      list.push({
        id: `hazard-${h.id}`,
        severity: sev,
        title: `${h.name} (${h.hazard_type.replace(/_/g, ' ')})`,
        agency: `${h.source} Spatial Hazard Registry`,
        issuedTime: 'Active Spatial Polygon',
        validUntil: 'Continuous Enforcement',
        affectedArea: h.contains_point
          ? `⚠️ INSIDE HAZARD ZONE (${locName})`
          : `${locName} (Distance to boundary: ${h.distance_km !== null && h.distance_km !== undefined ? `${Number(h.distance_km).toFixed(1)} km` : 'Nearby'})`,
        parameters: `Hazard Type: ${h.hazard_type} • Severity: ${h.severity} • Freshness: ${h.freshness}`,
        actionRequired: h.description || 'Maintain safe clearance outside designated hazard polygon.',
      });
    });

    return list;
  }, [safetyData, agentSafety, locName]);

  const filteredAlerts = alerts.filter((a) => {
    if (activeFilter === 'ALL') return true;
    return a.severity === activeFilter;
  });

  const warningCount = alerts.filter((a) => a.severity === 'WARNING').length;
  const alertCount = alerts.filter((a) => a.severity === 'ALERT').length;
  const advisoryCount = alerts.filter((a) => a.severity === 'ADVISORY').length;

  const overallStatus = isInland
    ? 'INLAND_BLOCKED'
    : safetyData?.status || agentSafety?.safety_status || 'EVALUATING';

  return (
    <div className="ocean-page-container">
      {/* Header Banner */}
      <header className="page-header-banner">
        <div className="page-header-main">
          <div className="page-breadcrumbs">
            <Link to="/" className="page-breadcrumb-crumb">{t('nav.home', 'Home')}</Link>
            <span className="page-breadcrumb-sep">/</span>
            <span className="page-breadcrumb-current">{t('nav.safety', 'Disaster & Safety')}</span>
          </div>
          <h1 className="page-title">
            {t('safety.title', 'Disaster & Maritime Safety Early Warning Center')}
            <span className="page-title-badge badge-alert">
              {isLoading ? 'Syncing Safety...' : `Status: ${overallStatus}`}
            </span>
          </h1>
          <p className="page-subtitle">
            {t(
              'safety.subtitle',
              'Real-time cyclone tracking, official marine alerts, spatial hazard polygons, and nearest safe harbor refuge from the backend Disaster & Safety Agent.'
            )}
          </p>
        </div>
        <div className="page-header-actions">
          <div className="coverage-pill">
            📍 Location: {locName} {isInland ? '(INLAND)' : `(${latitude.toFixed(2)}°N, ${longitude.toFixed(2)}°E)`}
          </div>
          <Link to="/ask" className="btn-page-action primary">
            <span>{t('nav.ask', 'Ask OCEANIS')}</span>
          </Link>
        </div>
      </header>

      {/* Inland Banner if applicable */}
      {isInland && (
        <div className="inland-alert-notice">
          <strong>📍 INLAND LOCATION DETECTED ({locName}):</strong> Marine swell, PFZ, and oceanographic hazard alerts are not applicable inland.
        </div>
      )}

      {errorMsg && (
        <div className="ocean-card" style={{ borderLeft: '4px solid #dc2626', marginBottom: '1rem', padding: '1rem' }}>
          <strong>Safety Service Error:</strong> {errorMsg}
        </div>
      )}

      {/* Backend Safety Assessment Summary Banner */}
      {safetyData && !isInland && (
        <div className="ocean-card" style={{ marginBottom: '1.25rem', padding: '1.25rem' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: '1rem' }}>
            <div>
              <h3 style={{ margin: 0 }}>
                Safety Assessment: <strong>{safetyData.status}</strong> (Confidence: {safetyData.confidence} • Freshness: {safetyData.data_freshness})
              </h3>
              <p style={{ margin: '0.35rem 0 0', color: '#475569' }}>
                {agentSafety?.recommendation || safetyData.reasons?.[0] || 'Evaluated against PostGIS hazard polygons, cyclone tracks, and official marine alerts.'}
              </p>
            </div>
            {safetyData.nearest_safe_port && (
              <div style={{ background: '#f0fdf4', border: '1px solid #bbf7d0', borderRadius: '8px', padding: '0.6rem 1rem' }}>
                <span style={{ fontSize: '0.75rem', color: '#166534', display: 'block', fontWeight: 700 }}>
                  DESIGNATED NEAREST SAFE PORT REFUGE
                </span>
                <strong style={{ color: '#14532d' }}>
                  ⚓ {safetyData.nearest_safe_port.name}{' '}
                  {safetyData.nearest_safe_port.distance_km !== undefined
                    ? `(${Number(safetyData.nearest_safe_port.distance_km).toFixed(1)} km / ${(Number(safetyData.nearest_safe_port.distance_km) * 0.539957).toFixed(1)} NM)`
                    : ''}
                </strong>
              </div>
            )}
          </div>
        </div>
      )}

      {/* Filter Tabs */}
      <div className="alerts-filter-bar">
        <button
          type="button"
          className={`filter-btn ${activeFilter === 'ALL' ? 'active' : ''}`}
          onClick={() => setActiveFilter('ALL')}
        >
          All Active Items ({alerts.length})
        </button>
        <button
          type="button"
          className={`filter-btn warning ${activeFilter === 'WARNING' ? 'active' : ''}`}
          onClick={() => setActiveFilter('WARNING')}
        >
          Severe Warnings ({warningCount})
        </button>
        <button
          type="button"
          className={`filter-btn alert ${activeFilter === 'ALERT' ? 'active' : ''}`}
          onClick={() => setActiveFilter('ALERT')}
        >
          Hazard Zones & Alerts ({alertCount})
        </button>
        <button
          type="button"
          className={`filter-btn advisory ${activeFilter === 'ADVISORY' ? 'active' : ''}`}
          onClick={() => setActiveFilter('ADVISORY')}
        >
          General Advisories ({advisoryCount})
        </button>
      </div>

      {/* Alerts Stream */}
      <div className="alerts-layout-grid">
        <div className="alerts-list-col">
          {isLoading ? (
            <div className="ocean-card" style={{ padding: '2rem', textAlign: 'center' }}>
              <strong>Querying backend Disaster & Safety Service...</strong>
            </div>
          ) : filteredAlerts.length === 0 ? (
            <div className="ocean-card" style={{ padding: '2rem', textAlign: 'center' }}>
              <h3 style={{ margin: '0 0 0.5rem', color: '#0f172a' }}>No active marine alerts</h3>
              <p style={{ margin: 0, color: '#475569' }}>
                {(safetyData?.active_alerts || []).length === 0
                  ? `No active official marine alerts, cyclone tracks, or hazard advisories matched the current filter within 150 km of ${locName}.`
                  : 'No items match the selected severity filter.'}
              </p>
              {safetyData?.reasons && safetyData.reasons.length > 0 && (
                <ul style={{ textAlign: 'left', marginTop: '1rem', color: '#334155' }}>
                  {safetyData.reasons.map((r, i) => (
                    <li key={i}>{r}</li>
                  ))}
                </ul>
              )}
            </div>
          ) : (
            filteredAlerts.map((item) => (
              <div key={item.id} className={`ocean-card alert-stream-card severity-${item.severity.toLowerCase()}`}>
                <div className="alert-card-top">
                  <div className="alert-severity-badge">
                    <span className="pulse-dot"></span>
                    <strong>{item.severity}</strong>
                  </div>
                  <span className="alert-agency-tag">{item.agency}</span>
                </div>

                <h3 className="alert-item-title">{item.title}</h3>

                <div className="alert-meta-grid">
                  <div className="alert-meta-item">
                    <span className="meta-lbl">Issued Time:</span>
                    <span className="meta-val">{item.issuedTime}</span>
                  </div>
                  <div className="alert-meta-item">
                    <span className="meta-lbl">Validity:</span>
                    <span className="meta-val">{item.validUntil}</span>
                  </div>
                  <div className="alert-meta-item full">
                    <span className="meta-lbl">Affected Marine Area:</span>
                    <span className="meta-val">{item.affectedArea}</span>
                  </div>
                </div>

                <div className="alert-parameters-box">
                  <strong>Observed / Registry Parameters:</strong>
                  <p>{item.parameters}</p>
                </div>

                <div className="alert-action-box">
                  <strong>Required Maritime Action:</strong>
                  <p>{item.actionRequired}</p>
                </div>

                <div className="alert-card-footer">
                  <button
                    type="button"
                    className="btn-query-safety"
                    onClick={() => navigate('/ask', { state: { initialQuery: `What are the active safety precautions for ${locName}?` } })}
                  >
                    <span>Evaluate Route Safety near {locName}</span>
                    <svg className="btn-arrow" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                      <line x1="5" y1="12" x2="19" y2="12" />
                      <polyline points="12 5 19 12 12 19" />
                    </svg>
                  </button>
                </div>
              </div>
            ))
          )}
        </div>

        {/* Right Column: Deterministic Guardrails & Backend Reasons */}
        <div className="alerts-sidebar-col">
          <div className="ocean-card guardrails-policy-card">
            <div className="card-top-header">
              <h3>Deterministic Safety Reasons & Guardrails</h3>
              <span className="badge-provenance">NON-OVERRIDABLE</span>
            </div>
            <p className="guardrail-desc">
              Diagnostic safety evaluation reasons returned by the OCEANIS Disaster & Safety Service for {locName}:
            </p>
            <ul className="guardrail-rule-list">
              {(safetyData?.reasons && safetyData.reasons.length > 0
                ? safetyData.reasons
                : ['No active official marine alerts in database for this coordinate.']
              ).map((reason, idx) => (
                <li key={idx}>
                  <strong>Audit Check {idx + 1}</strong>
                  <span>{reason}</span>
                </li>
              ))}
            </ul>

            <div className="guardrail-disclaimer">
              <span>⚠️ Official Decision Support System: Grounded in PostGIS hazard zones, cyclone tracks, and marine alert registries.</span>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};

export default DisasterSafetyPage;
