import React, { useState, useEffect } from 'react';
import { Link } from 'react-router-dom';
import { useLocationContext } from '../../context/LocationContext';
import { useLanguage } from '../../context/LanguageContext';
import { downloadOceanisReport, type OceanisReportType } from '../../utils/oceanisPdf';
import {
  fetchDynamicMarineConditions,
  fetchEarthObservations,
  fetchDisasterSafetyAssessment,
  type DynamicMarineConditionsData,
  type EarthObservationRecordContract,
  type SafetyAssessmentContract,
} from '../../services/api';
import './ReportsPage.css';

export const ReportsPage: React.FC = () => {
  const { selectedLocation, activeValidation } = useLocationContext();
  const { t } = useLanguage();

  const initialSector = selectedLocation?.city || selectedLocation?.name || 'Operational Sector';
  const [reportType, setReportType] = useState<OceanisReportType>('pfz-briefing');
  const [sector, setSector] = useState<string>(initialSector);
  const [includeProvenance, setIncludeProvenance] = useState<boolean>(true);
  const [isGenerating, setIsGenerating] = useState<boolean>(false);
  const [downloadSuccess, setDownloadSuccess] = useState<boolean>(false);
  const [downloadedFilename, setDownloadedFilename] = useState<string>('');
  const [downloadError, setDownloadError] = useState<string>('');

  const [liveMarine, setLiveMarine] = useState<DynamicMarineConditionsData | null>(null);
  const [liveEO, setLiveEO] = useState<EarthObservationRecordContract | null>(null);
  const [liveSafety, setLiveSafety] = useState<SafetyAssessmentContract | null>(null);

  useEffect(() => {
    if (selectedLocation?.name || selectedLocation?.city) {
      setSector(selectedLocation.city || selectedLocation.name);
    }
  }, [selectedLocation]);

  const lat = activeValidation?.latitude ?? selectedLocation?.lat ?? 17.6868;
  const lon = activeValidation?.longitude ?? selectedLocation?.lon ?? 83.2185;

  useEffect(() => {
    let isMounted = true;
    Promise.allSettled([
      fetchDynamicMarineConditions(lat, lon, sector),
      fetchEarthObservations(lat, lon, 'SST_AND_OPTICAL'),
      fetchDisasterSafetyAssessment(lat, lon, 150),
    ]).then(([mRes, eoRes, sRes]) => {
      if (!isMounted) return;
      if (mRes.status === 'fulfilled') setLiveMarine(mRes.value);
      if (eoRes.status === 'fulfilled') setLiveEO(eoRes.value);
      if (sRes.status === 'fulfilled') setLiveSafety(sRes.value);
    });
    return () => {
      isMounted = false;
    };
  }, [lat, lon, sector]);

  const handleGenerateReport = async (e: React.FormEvent) => {
    e.preventDefault();
    setIsGenerating(true);
    setDownloadSuccess(false);
    setDownloadError('');

    try {
      const filename = await downloadOceanisReport({
        reportType,
        sector,
        coordinates: coordsText,
        includeProvenance,
      });
      setDownloadedFilename(filename);
      setDownloadSuccess(true);
    } catch (error) {
      console.error('Failed to generate OCEANIS PDF report:', error);
      setDownloadError(t('reports.error_msg', 'The PDF could not be generated. Please review the report settings and try again.'));
    } finally {
      setIsGenerating(false);
    }
  };

  const formattedDate = new Date().toLocaleDateString('en-GB', {
    day: '2-digit',
    month: 'short',
    year: 'numeric',
  }).toUpperCase();

  const coordsText =
    selectedLocation?.coordinates ||
    `${Math.abs(lat).toFixed(4)}° ${lat >= 0 ? 'N' : 'S'}, ${Math.abs(lon).toFixed(4)}° ${lon >= 0 ? 'E' : 'W'}`;

  const safetyStatusStr = liveSafety?.status || liveMarine?.safety_status || 'EVALUATING';
  const waveStr =
    liveMarine?.wave_height_m !== null && liveMarine?.wave_height_m !== undefined
      ? `${liveMarine.wave_height_m}m`
      : 'Unavailable';
  const windStr =
    liveMarine?.wind_speed_kts !== null && liveMarine?.wind_speed_kts !== undefined
      ? `${liveMarine.wind_speed_kts} kts ${liveMarine.wind_direction_cardinal || ''}`
      : 'Unavailable';
  const chlStr =
    liveEO?.measurements?.chlorophyll_a_mg_m3 !== null && liveEO?.measurements?.chlorophyll_a_mg_m3 !== undefined
      ? `${liveEO.measurements.chlorophyll_a_mg_m3} mg/m³`
      : 'Unavailable';
  const sstStr =
    liveMarine?.sea_surface_temperature_c !== null && liveMarine?.sea_surface_temperature_c !== undefined
      ? `${liveMarine.sea_surface_temperature_c}°C`
      : liveEO?.measurements?.sea_surface_temperature_c !== null && liveEO?.measurements?.sea_surface_temperature_c !== undefined
      ? `${liveEO.measurements.sea_surface_temperature_c}°C`
      : 'Unavailable';

  return (
    <div className="ocean-page-container">
      {/* Header Banner */}
      <header className="page-header-banner">
        <div className="page-header-main">
          <div className="page-breadcrumbs">
            <Link to="/" className="page-breadcrumb-crumb">{t('nav.home', 'Home')}</Link>
            <span className="page-breadcrumb-sep">/</span>
            <span className="page-breadcrumb-current">{t('nav.reports', 'Reports')}</span>
          </div>
          <h1 className="page-title">
            {t('reports.title', 'Structured Marine Intelligence Report Generator')}
            <span className="page-title-badge badge-official">{t('reports.badge', 'Official Format')}</span>
          </h1>
          <p className="page-subtitle">
            {t('reports.subtitle', 'Generate printable operational dossiers, fishing advisories, passage briefings, and multi-agency provenance audits.')}
          </p>
        </div>
        <div className="page-header-actions">
          <Link to="/analytics" className="btn-page-action secondary">
            <span>{t('nav.analytics', 'View KPIs')}</span>
          </Link>
          <Link to="/ask" className="btn-page-action primary">
            <span>{t('nav.ask', 'Ask OCEANIS')}</span>
          </Link>
        </div>
      </header>

      {/* Main Grid */}
      <div className="reports-layout-grid">
        {/* Left Column: Report Configuration Form */}
        <div className="reports-left-col">
          <div className="ocean-card report-config-card">
            <div className="card-top-header">
              <h3>{t('reports.config_title', 'Report Parameters & Configuration')}</h3>
              <span className="badge-tool">{selectedLocation?.name || 'Active Location'}</span>
            </div>

            <form onSubmit={handleGenerateReport} className="report-form">
              <div className="form-field">
                <label>{t('reports.template_label', 'Report Template')}</label>
                <select
                  value={reportType}
                  onChange={(e) => setReportType(e.target.value as OceanisReportType)}
                  className="report-select"
                >
                  <option value="pfz-briefing">Daily Fishery & PFZ Advisory Briefing</option>
                  <option value="hydrographic-bulletin">Coastal Hydrographic & Sea State Bulletin</option>
                  <option value="passage-clearance">Pre-Voyage Passage Clearance & Safety Dossier</option>
                  <option value="cyclone-log">Cyclone & Severe Weather Incident Log</option>
                </select>
              </div>

              <div className="form-field">
                <label>{t('reports.sector_label', 'Target Operating Sector')}</label>
                <input
                  type="text"
                  value={sector}
                  onChange={(e) => setSector(e.target.value)}
                  className="report-select"
                  placeholder="Enter coastal sector or city"
                />
              </div>

              <div className="form-field checkbox-field">
                <label className="checkbox-label">
                  <input
                    type="checkbox"
                    checked={includeProvenance}
                    onChange={(e) => setIncludeProvenance(e.target.checked)}
                  />
                  <span>{t('reports.provenance_checkbox', 'Include institutional provenance attribution (INCOIS, IMD, Copernicus, Open-Meteo)')}</span>
                </label>
              </div>

              <button
                type="submit"
                className="btn-generate-report"
                disabled={isGenerating}
              >
                {isGenerating ? t('reports.generating', 'Compiling Multi-Agent Dossier...') : t('reports.generate_btn', 'Generate & Download PDF Report')}
              </button>

              {downloadSuccess && (
                <div className="report-success-box" role="status">
                  <span>✓ {t('reports.success_msg', 'Report compiled successfully for')} {sector}. {t('reports.ready_msg', 'Ready for maritime dispatch.')}</span>
                  <code>{downloadedFilename}</code>
                </div>
              )}

              {downloadError && (
                <div className="report-error-box" role="alert">{downloadError}</div>
              )}
            </form>
          </div>
        </div>

        {/* Right Column: Live Dossier Preview */}
        <div className="reports-right-col">
          <div className="ocean-card report-preview-card">
            <div className="card-top-header">
              <h3>{t('reports.preview_title', 'Live Document Preview (Real Backend Telemetry)')}</h3>
              <span className="badge-provenance">LIVE BRIEF</span>
            </div>

            <div className="dossier-paper">
              <div className="dossier-header">
                <div className="dossier-brand">
                  <strong>OCEANIS MARINE INTELLIGENCE SYSTEM</strong>
                  <span>Multi-Agent Decision & Provenance Dossier</span>
                </div>
                <div className="dossier-meta">
                  <span>Date: <strong>{formattedDate}</strong></span>
                  <span>Ref: <strong>OCN-RPT-{Math.round(lat * 100)}</strong></span>
                </div>
              </div>

              <hr className="dossier-rule" />

              <h4 className="dossier-title">
                {reportType === 'pfz-briefing' && 'DAILY FISHERY & POTENTIAL FISHING ZONE BRIEFING'}
                {reportType === 'hydrographic-bulletin' && 'COASTAL HYDROGRAPHIC & SEA STATE BULLETIN'}
                {reportType === 'passage-clearance' && 'PRE-VOYAGE PASSAGE CLEARANCE & SAFETY DOSSIER'}
                {reportType === 'cyclone-log' && 'CYCLONE & SEVERE WEATHER INCIDENT LOG'}
              </h4>

              <div className="dossier-section">
                <strong>1. OPERATIONAL SECTOR</strong>
                <p>
                  Location: {sector} • Coordinates: {coordsText} • Nearest Safe Port:{' '}
                  {liveSafety?.nearest_safe_port?.name || 'Designated Coastal Harbor'}
                </p>
              </div>

              <div className="dossier-section">
                <strong>2. LIVE SAFETY & SEA STATE ASSESSMENT</strong>
                <p>
                  Status: <span className="text-success">{safetyStatusStr}</span> • Significant Wave Height: {waveStr} • Wind: {windStr} • Active Alerts: {liveSafety?.active_alerts?.length ?? 0}
                </p>
              </div>

              <div className="dossier-section">
                <strong>3. BIO-OPTICAL & THERMAL TELEMETRY</strong>
                <p>
                  Coordinates ({coordsText}): Chlorophyll-a: {chlStr} • SST: {sstStr} • Ocean Colour: {liveEO?.measurements?.ocean_colour || 'Evaluated'}
                </p>
              </div>

              {includeProvenance && (
                <div className="dossier-section provenance">
                  <strong>4. INSTITUTIONAL DATA PROVENANCE AUDIT</strong>
                  <p>
                    • Marine Source: {liveMarine?.source || 'Open-Meteo Marine & INCOIS'} • EO Source: {liveEO?.source || 'Copernicus'} • Timestamp: {liveMarine?.retrieved_at ? new Date(liveMarine.retrieved_at).toLocaleString() : 'Current UTC'}
                  </p>
                </div>
              )}

              <div className="dossier-footer">
                <span>Certified by OCEANIS Multi-Agent Orchestrator</span>
                <span>Sector: {sector}</span>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};

export default ReportsPage;
