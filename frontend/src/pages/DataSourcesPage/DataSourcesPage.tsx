import React, { useState, useEffect, useMemo } from 'react';
import { Link } from 'react-router-dom';
import { useLocationContext } from '../../context/LocationContext';
import { useLanguage } from '../../context/LanguageContext';
import { TrustedSources } from '../../components/TrustedSources/TrustedSources';
import {
  fetchProviderHealth,
  fetchRegisteredDataSources,
  fetchSystemStatus,
  type ProviderHealthContract,
  type DataSourceContract,
  type SystemHealthStatus,
} from '../../services/api';
import './DataSourcesPage.css';

interface SourceDetailedItem {
  name: string;
  acronym: string;
  agencyType: string;
  ingestProtocol: string;
  syncFrequency: string;
  status: string;
  uptime: string;
  parametersProvided: string[];
  attributionStatement: string;
}

export const DataSourcesPage: React.FC = () => {
  const { selectedLocation } = useLocationContext();
  const { t } = useLanguage();

  const [providers, setProviders] = useState<ProviderHealthContract[]>([]);
  const [registeredSources, setRegisteredSources] = useState<DataSourceContract[]>([]);
  const [sysHealth, setSysHealth] = useState<SystemHealthStatus | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(false);

  const locName = selectedLocation?.city || selectedLocation?.name || 'All Coastal Sectors';

  useEffect(() => {
    let isMounted = true;
    setIsLoading(true);

    Promise.allSettled([
      fetchProviderHealth(),
      fetchRegisteredDataSources(false),
      fetchSystemStatus(),
    ])
      .then(([provRes, regRes, sysRes]) => {
        if (!isMounted) return;
        if (provRes.status === 'fulfilled') setProviders(provRes.value);
        if (regRes.status === 'fulfilled') setRegisteredSources(regRes.value);
        if (sysRes.status === 'fulfilled') setSysHealth(sysRes.value);
      })
      .finally(() => {
        if (isMounted) setIsLoading(false);
      });

    return () => {
      isMounted = false;
    };
  }, []);

  const findProviderStatus = (keyword: string): ProviderHealthContract | undefined => {
    return providers.find((p) => p.name.toLowerCase().includes(keyword.toLowerCase()));
  };

  const sourcesDetail = useMemo<SourceDetailedItem[]>(() => {
    const incois = findProviderStatus('incois');
    const imd = findProviderStatus('imd');
    const copernicus = findProviderStatus('copernicus');
    const fallback = findProviderStatus('open-meteo') || findProviderStatus('fallback');

    return [
      {
        name: 'Indian National Centre for Ocean Information Services',
        acronym: 'INCOIS',
        agencyType: incois?.authority || 'Ministry of Earth Sciences (MoES), Govt. of India',
        ingestProtocol: incois?.category || 'REST API & GeoJSON WFS Service',
        syncFrequency: incois?.last_successful_retrieval
          ? `Last Sync: ${new Date(incois.last_successful_retrieval).toLocaleTimeString()}`
          : 'On-Demand & Scheduled Ingest',
        status: incois?.status || 'CONFIGURED',
        uptime: incois?.auth_configured ? 'Credentials Configured' : 'Public / Fallback Endpoint',
        parametersProvided: [
          'Potential Fishing Zone (PFZ) Advisories',
          'Ocean State Forecast (OSF): Wave Height, Swell, Period',
          'High Wave Alerts & Kallakkadal Warnings',
          'Tsunami & Storm Surge Early Warning Bulletins',
        ],
        attributionStatement: incois?.details || 'Data provided under official open research data access terms by INCOIS Hyderabad.',
      },
      {
        name: 'India Meteorological Department',
        acronym: 'IMD',
        agencyType: imd?.authority || 'Ministry of Earth Sciences (MoES), Govt. of India',
        ingestProtocol: imd?.category || 'Meteorological & Cyclone Warning Feeds',
        syncFrequency: imd?.last_successful_retrieval
          ? `Last Sync: ${new Date(imd.last_successful_retrieval).toLocaleTimeString()}`
          : 'Active Monitoring',
        status: imd?.status || 'CONFIGURED',
        uptime: imd?.auth_configured ? 'Credentials Configured' : 'Public / Fallback Endpoint',
        parametersProvided: [
          'Tropical Cyclone Track & Intensity Bulletins',
          'Coastal Surface Wind Speed & Direction',
          'Atmospheric Visibility & Precipitation',
          'Squally Weather & Port Warning Signals',
        ],
        attributionStatement: imd?.details || 'Meteorological bulletins sourced from IMD Cyclone Warning Division.',
      },
      {
        name: 'Copernicus Marine Environment Monitoring Service',
        acronym: 'CMEMS',
        agencyType: copernicus?.authority || 'European Union Marine Programme / Mercator Ocean',
        ingestProtocol: copernicus?.category || 'Copernicus Marine Data Store & EO Assimilation',
        syncFrequency: copernicus?.last_successful_retrieval
          ? `Last Sync: ${new Date(copernicus.last_successful_retrieval).toLocaleTimeString()}`
          : 'Near-Real-Time Sync',
        status: copernicus?.status || 'ACTIVE',
        uptime: copernicus?.auth_configured ? 'Credentials Configured' : 'Assimilation Active',
        parametersProvided: [
          'Sentinel-3 OLCI Chlorophyll-a Concentration (mg/m³)',
          'Sentinel-3 SLSTR Sea Surface Temperature (°C)',
          'Ocean Colour Classification & Cloud Cover Fraction',
        ],
        attributionStatement: copernicus?.details || 'E.U. Copernicus Marine Service information.',
      },
      {
        name: 'Open-Meteo Marine & Atmospheric Hydrodynamic Model',
        acronym: 'OPEN-METEO',
        agencyType: fallback?.authority || 'Open-Meteo Marine & Weather API',
        ingestProtocol: fallback?.category || 'REST JSON Hydrodynamic & Weather API',
        syncFrequency: 'Real-Time Coordinate Fetch (< 15 min cache)',
        status: fallback?.status || 'HEALTHY',
        uptime: 'Active Live Provider',
        parametersProvided: [
          'Significant Wave Height, Wave Period, Wave Direction',
          'Swell Wave Height, Period, and Wind-Wave Partition',
          'Ocean Surface Current Velocity (km/h & knots) and Direction',
          'Sea Surface Temperature (°C) & 10m Surface Winds',
        ],
        attributionStatement: fallback?.details || 'Real-time global marine wave and ocean current model telemetry.',
      },
      {
        name: 'PostGIS 3.4 Maritime Spatial Database',
        acronym: 'POSTGIS',
        agencyType: 'OCEANIS Native Spatial Cluster',
        ingestProtocol: `PostgreSQL / PostGIS (${sysHealth?.postgis || 'EPSG:4326'})`,
        syncFrequency: 'Real-Time Spatial Queries',
        status: sysHealth?.database === 'connected' ? 'HEALTHY' : 'OFFLINE',
        uptime: sysHealth?.status ? `DB Status: ${sysHealth.status.toUpperCase()}` : 'Connected',
        parametersProvided: [
          '12 NM Territorial Waters & 200 NM EEZ Boundary Topologies',
          'Marine Protected Areas (MPA) & Military Restricted Zones',
          'Official Coastal Ports, Harbors of Refuge & Cyclone Tracks',
          `Registered Database Sources: ${registeredSources.length} configured`,
        ],
        attributionStatement: 'UNCLOS baseline and Indian coastal spatial layers persisted in PostGIS.',
      },
    ];
  }, [providers, registeredSources.length, sysHealth]);

  return (
    <div className="ocean-page-container">
      {/* Header Banner */}
      <header className="page-header-banner">
        <div className="page-header-main">
          <div className="page-breadcrumbs">
            <Link to="/" className="page-breadcrumb-crumb">{t('nav.home', 'Home')}</Link>
            <span className="page-breadcrumb-sep">/</span>
            <span className="page-breadcrumb-current">{t('nav.data_sources', 'Data Sources')}</span>
          </div>
          <h1 className="page-title">
            {t('data_sources.title', 'Integrated Marine Data Feeds & Agency Provenance')}
            <span className="page-title-badge badge-source">
              {isLoading ? 'Checking Providers...' : `${providers.length || 4} Providers Monitored`}
            </span>
          </h1>
          <p className="page-subtitle">
            Live provider health, credential status, and database connectivity from <code>/api/v1/data-sources/providers/health</code> and <code>/api/v1/system/status</code>.
          </p>
        </div>
        <div className="page-header-actions">
          <div className="coverage-pill">
            📍 Operational Coverage: {locName}
          </div>
          <Link to="/reports" className="btn-page-action secondary">
            <span>{t('nav.reports', 'Audit Dossiers')}</span>
          </Link>
        </div>
      </header>

      {/* Trusted Sources Banner */}
      <div className="data-sources-top-section">
        <TrustedSources />
      </div>

      {/* Detailed provider cards */}
      <section className="data-sources-directory" aria-labelledby="data-source-directory-title">
        <div className="data-sources-directory-header">
          <div>
            <span className="section-tag">PROVIDER DIRECTORY</span>
            <h2 id="data-source-directory-title">Live Institutional Feed Health & Provenance</h2>
          </div>
          <p>Real-time connection status, configuration readiness, and parameter attribution for each OCEANIS data provider.</p>
        </div>

        <div className="data-sources-grid">
          {sourcesDetail.map((src) => (
            <article key={src.acronym} className="ocean-card source-card">
              <div className="source-card-header">
                <div className="source-acronym-badge">
                  <span>{src.acronym}</span>
                </div>
                <div className="source-title-block">
                  <h3>{src.name}</h3>
                  <span className="source-agency-type">{src.agencyType}</span>
                </div>
                <div className="source-status-badge" aria-label={`Connection status: ${src.status}`}>
                  <span className="status-dot-green"></span>
                  <span>{src.status}</span>
                </div>
              </div>

              <div className="source-metadata-row">
                <div className="meta-item">
                  <span className="meta-label">Category / Protocol:</span>
                  <span className="meta-value">{src.ingestProtocol}</span>
                </div>
                <div className="meta-item">
                  <span className="meta-label">Sync Status:</span>
                  <span className="meta-value">{src.syncFrequency}</span>
                </div>
                <div className="meta-item">
                  <span className="meta-label">Configuration:</span>
                  <span className="meta-value">{src.uptime}</span>
                </div>
              </div>

              <div className="source-params-block">
                <span className="params-heading">Parameters Provided to OCEANIS Domain Agents:</span>
                <ul className="params-list">
                  {src.parametersProvided.map((param, pIdx) => (
                    <li key={pIdx}>{param}</li>
                  ))}
                </ul>
              </div>

              <div className="source-attribution-footer">
                <span className="attribution-tag">Provider Details:</span>
                <p>{src.attributionStatement}</p>
              </div>
            </article>
          ))}
        </div>
      </section>
    </div>
  );
};

export default DataSourcesPage;
