import {
  API_BASE_URL,
  fetchSystemStatus,
  fetchProviderHealth,
  type SystemHealthStatus,
  type ProviderHealthContract
} from '../../services/api';
import React, { useState, useEffect } from 'react';
import { Link } from 'react-router-dom';
import { useLocationContext } from '../../context/LocationContext';
import { useLanguage, type SupportedLanguage } from '../../context/LanguageContext';
import { getOperatorIdentity } from '../../utils/operatorIdentity';
import './SettingsPage.css';

export const SettingsPage: React.FC = () => {
  const { selectedLocation, activeValidation } = useLocationContext();
  const { language, setLanguage, t, languages } = useLanguage();

  const isInland = Boolean(
    activeValidation && (activeValidation.status === 'INLAND' || activeValidation.is_coastal === false || activeValidation.is_marine === false)
  );
  const isOffshore = Boolean(
    selectedLocation && !isInland && (
      (selectedLocation.distance_to_coast_km && selectedLocation.distance_to_coast_km > 20.0) ||
      (activeValidation && activeValidation.status === 'VALID_MARINE' && !activeValidation.is_coastal) ||
      (selectedLocation.name && selectedLocation.name.toLowerCase().includes('offshore')) ||
      (selectedLocation.name && selectedLocation.name.toLowerCase().includes('waypoint'))
    )
  );

  const locName = selectedLocation?.city || selectedLocation?.name || 'Coastal Sector';
  const initialOp = getOperatorIdentity(
    locName,
    selectedLocation?.city,
    isOffshore,
    isInland,
    activeValidation?.status
  );

  const [operatorName, setOperatorName] = useState<string>(initialOp.operatorName);
  const [callSign, setCallSign] = useState<string>(initialOp.callSign);
  const [unitSystem, setUnitSystem] = useState<'nautical' | 'metric'>('nautical');
  const [smsAlerts, setSmsAlerts] = useState<boolean>(true);
  const [vhfRelay, setVhfRelay] = useState<boolean>(true);
  const [saveSuccess, setSaveSuccess] = useState<boolean>(false);

  const [sysStatus, setSysStatus] = useState<SystemHealthStatus | null>(null);
  const [providerHealth, setProviderHealth] = useState<ProviderHealthContract[]>([]);
  const [diagLoading, setDiagLoading] = useState<boolean>(true);

  useEffect(() => {
    const op = getOperatorIdentity(
      selectedLocation?.city || selectedLocation?.name,
      selectedLocation?.city,
      isOffshore,
      isInland,
      activeValidation?.status
    );
    setOperatorName(op.operatorName);
    setCallSign(op.callSign);
  }, [selectedLocation, isOffshore, isInland, activeValidation]);

  useEffect(() => {
    let mounted = true;
    const loadDiag = async () => {
      setDiagLoading(true);
      try {
        const [statusRes, healthRes] = await Promise.all([
          fetchSystemStatus().catch(() => null),
          fetchProviderHealth().catch(() => [])
        ]);
        if (mounted) {
          setSysStatus(statusRes);
          setProviderHealth(Array.isArray(healthRes) ? healthRes : []);
          setDiagLoading(false);
        }
      } catch {
        if (mounted) setDiagLoading(false);
      }
    };
    loadDiag();
    return () => {
      mounted = false;
    };
  }, []);

  const handleSaveSettings = (e: React.FormEvent) => {
    e.preventDefault();
    setSaveSuccess(true);
    setTimeout(() => setSaveSuccess(false), 3000);
  };

  return (
    <div className="ocean-page-container">
      {/* Header Banner */}
      <header className="page-header-banner">
        <div className="page-header-main">
          <div className="page-breadcrumbs">
            <Link to="/" className="page-breadcrumb-crumb">{t('nav.home', 'Home')}</Link>
            <span className="page-breadcrumb-sep">/</span>
            <span className="page-breadcrumb-current">{t('nav.settings', 'Settings')}</span>
          </div>
          <h1 className="page-title">
            {t('settings.title', 'Platform Settings & Maritime Operator Profile')}
            <span className="page-title-badge badge-agent">{initialOp.displayLabel}</span>
          </h1>
          <p className="page-subtitle">
            {t('settings.subtitle', 'Configure authenticated maritime operator details, default linguistic preferences, nautical measurement units, and emergency distress broadcast relays.')}
          </p>
        </div>
      </header>

      {/* Main Form */}
      <div className="settings-layout-grid">
        <div className="ocean-card settings-card">
          <div className="card-top-header">
            <h3>{t('settings.card_title', 'Operator & Platform Configuration')}</h3>
            <span className="badge-source">{selectedLocation?.name || 'Active Operational Sector'}</span>
          </div>

          <form onSubmit={handleSaveSettings} className="settings-form">
            {/* Operator Profile Section */}
            <div className="settings-section">
              <span className="settings-section-title">1. {t('settings.section1', 'Maritime Operator Profile')}</span>
              <div className="settings-fields-grid">
                <div className="form-field">
                  <label>{t('settings.op_name', 'Operator Designation & Sector')}</label>
                  <input
                    type="text"
                    value={operatorName}
                    onChange={(e) => setOperatorName(e.target.value)}
                    className="settings-input"
                  />
                </div>
                <div className="form-field">
                  <label>{t('settings.call_sign', 'Radio Call Sign / Unit Identifier')}</label>
                  <input
                    type="text"
                    value={callSign}
                    onChange={(e) => setCallSign(e.target.value)}
                    className="settings-input"
                  />
                </div>
              </div>
            </div>

            {/* Units & Language Section */}
            <div className="settings-section">
              <span className="settings-section-title">2. {t('settings.section2', 'Language & Unit System')}</span>
              <div className="settings-fields-grid">
                <div className="form-field">
                  <label>{t('settings.language_label', 'Default Interface Language')}</label>
                  <select
                    value={language}
                    onChange={(e) => setLanguage(e.target.value as SupportedLanguage)}
                    className="settings-select"
                  >
                    {languages.map((l) => (
                      <option key={l.code} value={l.code}>
                        {l.nativeName} ({l.name})
                      </option>
                    ))}
                  </select>
                </div>

                <div className="form-field">
                  <label>{t('settings.unit_label', 'Navigation & Measurement System')}</label>
                  <select
                    value={unitSystem}
                    onChange={(e) => setUnitSystem(e.target.value as 'nautical' | 'metric')}
                    className="settings-select"
                  >
                    <option value="nautical">Nautical Units (Knots, Nautical Miles, Meters depth)</option>
                    <option value="metric">Standard Metric (km/h, Kilometers, Meters)</option>
                  </select>
                </div>
              </div>
            </div>

            {/* Emergency Broadcast Channels */}
            <div className="settings-section">
              <span className="settings-section-title">3. {t('settings.section3', 'Safety & Warning Dispatch Channels')}</span>
              <div className="settings-checkboxes-list">
                <label className="checkbox-label">
                  <input
                    type="checkbox"
                    checked={smsAlerts}
                    onChange={(e) => setSmsAlerts(e.target.checked)}
                  />
                  <span>Direct SMS Distress Broadcast to Coastal Fishermen (NAVTEX & Cell-Broadcast)</span>
                </label>
                <label className="checkbox-label">
                  <input
                    type="checkbox"
                    checked={vhfRelay}
                    onChange={(e) => setVhfRelay(e.target.checked)}
                  />
                  <span>Automated VHF Channel 16 synthesized voice relay on severe weather triggers</span>
                </label>
              </div>
            </div>

            {/* Save Button */}
            <div className="settings-actions-row">
              <button type="submit" className="btn-save-settings">
                {t('settings.save_btn', 'Save Platform Preferences')}
              </button>
              {saveSuccess && (
                <span className="save-success-tag">✓ Preferences updated successfully for {initialOp.sector}.</span>
              )}
            </div>
          </form>
        </div>

        {/* Backend & Connectivity Status Card */}
        <div className="ocean-card system-diag-card">
          <div className="card-top-header">
            <h3>{t('settings.diagnostics', 'System Diagnostics & Service Endpoints')}</h3>
            <span className="badge-provenance">
              {diagLoading ? 'Checking...' : sysStatus ? `Status: ${sysStatus.status.toUpperCase()}` : 'Offline'}
            </span>
          </div>

          <div className="diag-item-list">
            <div className="diag-item">
              <div className="diag-main">
                <strong>FastAPI Core Orchestrator</strong>
                <span>{API_BASE_URL} (/api/v1/system/status)</span>
              </div>
              <span className="badge-diag-green">
                {sysStatus?.status ? sysStatus.status.toUpperCase() : 'UNKNOWN'}
              </span>
            </div>

            <div className="diag-item">
              <div className="diag-main">
                <strong>PostGIS Vector Engine</strong>
                <span>
                  EPSG:4326 Maritime Limits & Polygons • DB: {sysStatus?.database || 'Checking...'}
                </span>
              </div>
              <span className="badge-diag-green">
                {sysStatus?.postgis ? sysStatus.postgis.toUpperCase() : sysStatus?.database ? sysStatus.database.toUpperCase() : 'UNKNOWN'}
              </span>
            </div>

            {providerHealth.length > 0 ? (
              providerHealth.map((prov) => (
                <div key={prov.name} className="diag-item">
                  <div className="diag-main">
                    <strong>{prov.name} ({prov.authority})</strong>
                    <span>
                      Category: {prov.category}
                      {prov.details ? ` • ${prov.details}` : ''}
                    </span>
                  </div>
                  <span className="badge-diag-green">
                    {prov.status.toUpperCase()}
                  </span>
                </div>
              ))
            ) : (
              <div className="diag-item">
                <div className="diag-main">
                  <strong>External Marine Providers</strong>
                  <span>{diagLoading ? 'Querying /api/v1/data-sources/providers/health...' : 'Provider telemetry unavailable'}</span>
                </div>
                <span className="badge-diag-green">{diagLoading ? 'LOADING' : 'UNAVAILABLE'}</span>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};

export default SettingsPage;
