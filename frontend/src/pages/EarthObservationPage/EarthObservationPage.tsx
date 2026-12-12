import React, { useState, useEffect, useMemo } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useLocationContext } from '../../context/LocationContext';
import {
  fetchEarthObservations,
  assessEarthObservationAgent,
  type EarthObservationRecordContract,
  type EarthObservationAgentAssessment,
} from '../../services/api';
import './EarthObservationPage.css';

// Satellite Imagery Assets
import satCyclone from '../../assets/images/satellite_cyclone_radar.jpg';
import satEarth from '../../assets/images/hero_satellite_earth.jpg';
import satHarbour from '../../assets/images/coastal_harbour_port.jpg';
import satWaves from '../../assets/images/hero_ocean_waves.jpg';
import satGeo from '../../assets/images/geospatial_gis_coastline.jpg';
import satOps from '../../assets/images/marine_operations_vessel.jpg';
import satSafety from '../../assets/images/hero_maritime_safety.jpg';

interface SatelliteProductCard {
  id: string;
  name: string;
  category: string;
  image: string;
  value: string;
  interpretation: string;
  source: string;
  observationTime: string;
  freshness: string;
  location: string;
  description: string;
  qaScore: string;
}

interface SatellitePass {
  id: string;
  mission: string;
  sensor: string;
  agency: string;
  passTime: string;
  resolution: string;
  cloudCover: string;
  quality: 'EXCELLENT' | 'GOOD' | 'PARTIAL CLOUD';
  spectralBands: string;
  primaryParameter: string;
  description: string;
}

export const EarthObservationPage: React.FC = () => {
  const navigate = useNavigate();
  const { selectedLocation, activeValidation } = useLocationContext();

  const [selectedPass, setSelectedPass] = useState<string>('live-pass');
  const [selectedProduct, setSelectedProduct] = useState<SatelliteProductCard | null>(null);
  const [eoRecord, setEoRecord] = useState<EarthObservationRecordContract | null>(null);
  const [eoAgent, setEoAgent] = useState<EarthObservationAgentAssessment | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const locName = selectedLocation?.name || selectedLocation?.city || activeValidation?.location_name || 'Visakhapatnam Coast';
  const latitude = activeValidation?.latitude ?? selectedLocation?.lat ?? 17.6868;
  const longitude = activeValidation?.longitude ?? selectedLocation?.lon ?? 83.2185;
  const isInland =
    activeValidation?.status === 'INLAND' ||
    (!activeValidation?.is_coastal && !activeValidation?.is_marine && Boolean(selectedLocation?.name));

  useEffect(() => {
    let isMounted = true;
    if (isInland) {
      setEoRecord(null);
      setEoAgent(null);
      return;
    }

    setIsLoading(true);
    setErrorMsg(null);

    async function loadEOData() {
      try {
        const [obsRes, agentRes] = await Promise.allSettled([
          fetchEarthObservations(latitude, longitude, 'SST_AND_OPTICAL'),
          assessEarthObservationAgent({ latitude, longitude }),
        ]);

        if (!isMounted) return;

        if (obsRes.status === 'fulfilled') {
          setEoRecord(obsRes.value);
        } else {
          setEoRecord(null);
        }

        if (agentRes.status === 'fulfilled') {
          setEoAgent(agentRes.value);
        } else {
          setEoAgent(null);
        }

        if (obsRes.status === 'rejected' && agentRes.status === 'rejected') {
          setErrorMsg(obsRes.reason?.message || 'Unable to retrieve Earth Observation telemetry from backend.');
        }
      } catch (err: any) {
        if (isMounted) {
          setErrorMsg(err?.message || 'Failed to load Earth Observation data.');
        }
      } finally {
        if (isMounted) {
          setIsLoading(false);
        }
      }
    }

    loadEOData();

    return () => {
      isMounted = false;
    };
  }, [latitude, longitude, isInland]);

  const satelliteProducts = useMemo<SatelliteProductCard[]>(() => {
    const coordsLabel = `${locName} (${latitude.toFixed(4)}° N, ${longitude.toFixed(4)}° E)`;
    if (isInland) {
      return [
        {
          id: 'inland-notice',
          name: 'Marine Satellite Channels Blocked',
          category: 'Inland Sector',
          image: satEarth,
          value: 'UNAVAILABLE (INLAND)',
          interpretation: 'Marine SST, Chlorophyll-a, and Ocean Colour satellite products are only available for coastal and offshore waters.',
          source: 'PostGIS Coastal Boundary Guardrail',
          observationTime: 'N/A',
          freshness: 'INLAND BLOCKED',
          location: coordsLabel,
          description: 'Please select a coastal port or marine coordinate to view satellite Earth Observation products.',
          qaScore: 'N/A',
        },
      ];
    }

    const sst = eoRecord?.measurements?.sea_surface_temperature_c ?? eoAgent?.observations?.sea_surface_temperature_c ?? null;
    const chl = eoRecord?.measurements?.chlorophyll_a_mg_m3 ?? eoAgent?.observations?.chlorophyll_a_mg_m3 ?? null;
    const colour = eoRecord?.measurements?.ocean_colour ?? eoAgent?.observations?.ocean_colour ?? null;
    const cloud = eoRecord?.measurements?.cloud_cover_percent ?? eoAgent?.observations?.cloud_cover_percent ?? null;
    const solar = eoRecord?.measurements?.solar_radiation_w_m2 ?? eoAgent?.observations?.solar_radiation_w_m2 ?? null;

    const source = eoRecord?.source || eoAgent?.observations?.source || 'Copernicus / Open-Meteo EO';
    const platform = eoRecord?.metadata?.satellite_platform || eoAgent?.observations?.satellite_platform || 'Sentinel-3 / Multi-Sensor';
    const sensor = eoRecord?.metadata?.sensor_instrument || eoAgent?.observations?.sensor_instrument || 'OLCI / SLSTR';
    const obsTime = eoRecord?.observed_at
      ? new Date(eoRecord.observed_at).toLocaleString()
      : eoAgent?.observations?.observed_at
      ? new Date(eoAgent.observations.observed_at).toLocaleString()
      : 'Unavailable';
    const freshness = eoAgent?.data_freshness || (eoRecord ? 'FRESH' : 'UNAVAILABLE');
    const qualityFlag = eoRecord?.quality_flag || eoAgent?.observation_quality || 'OPERATIONAL_QUALITY';
    const confStr = eoAgent ? `${Math.round(eoAgent.confidence * 100)}% (${qualityFlag})` : qualityFlag;

    return [
      {
        id: 'sst',
        name: 'Sea Surface Temperature (SST)',
        category: 'Thermal Radiometry',
        image: satCyclone,
        value: sst !== null ? `${sst} °C (${eoAgent?.indicators?.sst_status || 'Observed'})` : 'UNAVAILABLE',
        interpretation:
          sst !== null
            ? eoAgent?.recommendation || `Observed sea surface temperature of ${sst}°C at ${coordsLabel}.`
            : 'Sea Surface Temperature (SST) satellite measurement is currently unavailable for this coordinate.',
        source: `${source} (${platform})`,
        observationTime: obsTime,
        freshness,
        location: coordsLabel,
        description:
          eoAgent?.explanation ||
          'Thermal infrared radiometry measuring sea surface temperature and thermal front indicators.',
        qaScore: confStr,
      },
      {
        id: 'chlorophyll',
        name: 'Chlorophyll-a Concentration',
        category: 'Ocean Colour Bio-Optics',
        image: satEarth,
        value: chl !== null ? `${chl} mg/m³ (${eoAgent?.indicators?.chlorophyll_status || 'Observed'})` : 'UNAVAILABLE',
        interpretation:
          chl !== null
            ? `Surface phytoplankton chlorophyll-a concentration of ${chl} mg/m³ (${eoAgent?.indicators?.chlorophyll_status || 'Bio-optical retrieval'}).`
            : 'Chlorophyll-a optical concentration is currently unavailable for this coordinate.',
        source: `${source} (${sensor})`,
        observationTime: obsTime,
        freshness,
        location: coordsLabel,
        description:
          'Multispectral ocean colour reflectance measuring surface chlorophyll-a concentration as a proxy for phytoplankton biomass.',
        qaScore: confStr,
      },
      {
        id: 'ocean-colour',
        name: 'Ocean Colour Classification',
        category: 'Coastal Water Clarity',
        image: satHarbour,
        value: colour ? `${colour}` : 'UNAVAILABLE',
        interpretation:
          colour
            ? `Water mass optical classification: ${colour} (${eoAgent?.indicators?.ocean_colour_status || 'Verified'}).`
            : 'Ocean colour classification is unavailable for this coordinate.',
        source: `${source} (${sensor})`,
        observationTime: obsTime,
        freshness,
        location: coordsLabel,
        description:
          'Optical water mass classification derived from surface chlorophyll-a and spectral attenuation characteristics.',
        qaScore: confStr,
      },
      {
        id: 'cloud-cover',
        name: 'Cloud Cover & Optical Observability',
        category: 'Atmospheric Profiling',
        image: satWaves,
        value: cloud !== null ? `${cloud}% (${eoAgent?.indicators?.optical_observability || 'Measured'})` : 'UNAVAILABLE',
        interpretation:
          cloud !== null
            ? `Satellite pass cloud cover fraction is ${cloud}% (Optical observability: ${eoAgent?.indicators?.optical_observability || 'NORMAL'}).`
            : 'Cloud cover percentage is unavailable for this coordinate.',
        source,
        observationTime: obsTime,
        freshness,
        location: coordsLabel,
        description:
          'Cloud cover fraction determining optical sensor visibility and radiometric retrieval confidence.',
        qaScore: confStr,
      },
      {
        id: 'solar-radiation',
        name: 'Shortwave Solar Irradiance',
        category: 'Radiometric Flux',
        image: satGeo,
        value: solar !== null ? `${solar} W/m²` : 'UNAVAILABLE',
        interpretation:
          solar !== null
            ? `Downwelling shortwave solar radiation of ${solar} W/m² driving surface photic zone heating and photosynthesis.`
            : 'Solar radiation flux is currently unavailable from the Earth Observation provider.',
        source,
        observationTime: obsTime,
        freshness,
        location: coordsLabel,
        description:
          'Direct and diffuse shortwave solar irradiance reaching the sea surface.',
        qaScore: confStr,
      },
      {
        id: 'temporal-trend',
        name: 'Temporal Pass Comparison',
        category: 'Multi-Pass Delta',
        image: satOps,
        value:
          eoAgent?.temporal_comparison?.has_historical_data && eoAgent.temporal_comparison.sst_change_c != null
            ? `ΔSST: ${eoAgent.temporal_comparison.sst_change_c > 0 ? '+' : ''}${eoAgent.temporal_comparison.sst_change_c}°C (${eoAgent.temporal_comparison.sst_trend})`
            : 'INSUFFICIENT HISTORICAL PASSES',
        interpretation:
          eoAgent?.temporal_comparison?.summary ||
          'Temporal comparison requires at least two consecutive satellite passes persisted for this coordinate.',
        source: 'OCEANIS EO Temporal Engine',
        observationTime: obsTime,
        freshness,
        location: coordsLabel,
        description:
          'Compares the latest satellite pass against the previous historical pass to detect warming/cooling trends and chlorophyll shifts.',
        qaScore: eoAgent?.temporal_comparison?.status || 'INSUFFICIENT_DATA',
      },
      {
        id: 'tsm-turbidity',
        name: 'Total Suspended Matter (TSM)',
        category: 'Multispectral Turbidity',
        image: satSafety,
        value: 'UNAVAILABLE (No Local Sensor Feed)',
        interpretation:
          'Dedicated Level-2 Total Suspended Matter (g/m³) sediment channel is not ingested for this coordinate; no synthetic turbidity value is shown.',
        source: 'Unavailable',
        observationTime: 'N/A',
        freshness: 'UNAVAILABLE',
        location: coordsLabel,
        description:
          'Explicit unavailable state: OCEANIS does not fabricate suspended sediment values when an upstream sensor channel is absent.',
        qaScore: 'UNAVAILABLE',
      },
    ];
  }, [eoRecord, eoAgent, locName, latitude, longitude, isInland]);

  const passes = useMemo<SatellitePass[]>(() => {
    const platform = eoRecord?.metadata?.satellite_platform || eoAgent?.observations?.satellite_platform || 'Sentinel-3 / Assimilation';
    const sensor = eoRecord?.metadata?.sensor_instrument || eoAgent?.observations?.sensor_instrument || 'OLCI & SLSTR';
    const source = eoRecord?.source || eoAgent?.observations?.source || 'Copernicus / Open-Meteo';
    const obsTime = eoRecord?.observed_at
      ? new Date(eoRecord.observed_at).toLocaleString()
      : 'Unavailable';
    const cloudVal = eoRecord?.measurements?.cloud_cover_percent ?? eoAgent?.observations?.cloud_cover_percent;
    const cloudStr = cloudVal !== null && cloudVal !== undefined ? `${cloudVal}%` : 'Unavailable';
    const qual: 'EXCELLENT' | 'GOOD' | 'PARTIAL CLOUD' =
      typeof cloudVal === 'number' && cloudVal > 50 ? 'PARTIAL CLOUD' : 'GOOD';

    return [
      {
        id: 'live-pass',
        mission: platform,
        sensor,
        agency: source,
        passTime: obsTime,
        resolution: eoRecord?.data_type || 'OBSERVATION_ASSIMILATION',
        cloudCover: cloudStr,
        quality: qual,
        spectralBands: eoRecord?.product_type || 'SST_AND_OPTICAL',
        primaryParameter: 'SST, Chlorophyll-a, Ocean Colour, Cloud Cover & Solar Irradiance',
        description:
          eoAgent?.explanation ||
          'Live Earth Observation telemetry record retrieved from backend for the active marine coordinate.',
      },
    ];
  }, [eoRecord, eoAgent]);

  const activePassData = passes.find((p) => p.id === selectedPass) || passes[0];

  const handleQueryAgent = (productName?: string) => {
    const query = productName
      ? `Provide detailed remote sensing analysis for ${productName} near ${locName}.`
      : `Analyze recent satellite observations (${activePassData.sensor}) and explain SST and chlorophyll patterns near ${locName}.`;
    navigate('/ask-oceanis', { state: { initialQuery: query } });
  };

  return (
    <div className="ocean-page-container eo-page-root">
      {/* PAGE HEADER BANNER */}
      <header className="page-header-banner">
        <div className="page-header-main">
          <div className="page-breadcrumbs">
            <Link to="/" className="page-breadcrumb-crumb">Home</Link>
            <span className="page-breadcrumb-sep">/</span>
            <span className="page-breadcrumb-current">Earth Observation</span>
          </div>
          <h1 className="page-title">
            Satellite Earth Observation & Remote Sensing Telemetry
            <span className="page-title-badge badge-agent">
              {isLoading ? 'Syncing EO...' : eoAgent ? `Quality: ${eoAgent.observation_quality}` : 'EO Agent'}
            </span>
          </h1>
          <p className="page-subtitle">
            Real-time satellite & assimilation telemetry for <strong>{locName}</strong> ({latitude.toFixed(4)}°N, {longitude.toFixed(4)}°E) • Source: {eoRecord?.source || 'Earth Observation Service'}.
          </p>
        </div>
        <div className="page-header-actions">
          <button
            type="button"
            className="btn-page-action primary"
            onClick={() => handleQueryAgent()}
          >
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
              <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />
            </svg>
            <span>Query EO Agent</span>
          </button>
        </div>
      </header>

      {errorMsg && (
        <div className="ocean-card" style={{ borderLeft: '4px solid #dc2626', marginBottom: '1rem', padding: '1rem' }}>
          <strong>Earth Observation Error:</strong> {errorMsg}
        </div>
      )}

      {/* SECTION 1: EARTH OBSERVATION VISUAL CARDS */}
      <section className="eo-visual-products-section" aria-label="Earth Observation Products">
        <div className="section-header-compact">
          <div>
            <h2 className="section-title-sm">Earth Observation Channels — {locName}</h2>
            <span className="section-meta-tag">
              Confidence: {eoAgent ? `${Math.round(eoAgent.confidence * 100)}%` : 'N/A'} • Freshness: {eoAgent?.data_freshness || 'LIVE'}
            </span>
          </div>
          <div className="eo-status-pill">
            <span className="live-dot pulse" />
            <span>{eoRecord?.metadata?.satellite_platform || 'SENTINEL-3 / COPERNICUS EO'}</span>
          </div>
        </div>

        <div className="eo-product-cards-grid">
          {satelliteProducts.map((card) => (
            <div key={card.id} className="ocean-card eo-visual-card">
              <div
                className="eo-card-media"
                style={{ backgroundImage: `url(${card.image})` }}
              >
                <div className="eo-card-media-overlay" />
                <div className="eo-media-top-badges">
                  <span className="eo-badge-category">{card.category}</span>
                  <span className="eo-badge-freshness">{card.freshness}</span>
                </div>
                <div className="eo-media-metric-banner">
                  <span className="eo-metric-lbl">Measured Value</span>
                  <strong className="eo-metric-val">{card.value}</strong>
                </div>
              </div>

              <div className="eo-card-body">
                <h3 className="eo-product-name">{card.name}</h3>
                <p className="eo-interpretation-text">{card.interpretation}</p>

                <div className="eo-card-meta-list">
                  <div className="eo-meta-item">
                    <span className="meta-k">Data Source:</span>
                    <strong className="meta-v">{card.source}</strong>
                  </div>
                  <div className="eo-meta-item">
                    <span className="meta-k">Observation Time:</span>
                    <span className="meta-v">{card.observationTime}</span>
                  </div>
                  <div className="eo-meta-item">
                    <span className="meta-k">Coverage Grid:</span>
                    <span className="meta-v">{card.location}</span>
                  </div>
                </div>

                <button
                  type="button"
                  className="btn-view-analysis"
                  onClick={() => setSelectedProduct(card)}
                >
                  <span>View Analysis</span>
                  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
                    <line x1="5" y1="12" x2="19" y2="12" />
                    <polyline points="12 5 19 12 12 19" />
                  </svg>
                </button>
              </div>
            </div>
          ))}
        </div>
      </section>

      {/* SECTION 2: SATELLITE PASS & AGENT EVIDENCE WORKSPACE */}
      <section className="eo-deep-workspace-section" aria-label="Orbital Pass and Radiometric Inspector">
        <div className="section-header-compact">
          <h2 className="section-title-sm">Ingested Satellite Pass & Agent Evidence Provenance</h2>
          <span className="section-meta-tag">Real Backend EO Telemetry</span>
        </div>

        <div className="eo-layout-grid">
          <div className="eo-left-col">
            <div className="ocean-card pass-list-card">
              <div className="card-top-header">
                <h3>Active Satellite Pass</h3>
                <span className="badge-source">{passes.length} Active Record</span>
              </div>
              <p className="card-desc">
                Active satellite observation record ingested into OCEANIS for {locName}.
              </p>

              <div className="pass-selector-list">
                {passes.map((pass) => (
                  <button
                    key={pass.id}
                    type="button"
                    className={`pass-item-btn ${selectedPass === pass.id ? 'active' : ''}`}
                    onClick={() => setSelectedPass(pass.id)}
                  >
                    <div className="pass-btn-header">
                      <strong className="pass-mission">{pass.mission}</strong>
                      <span className={`pass-qual-badge qual-${pass.quality.toLowerCase().replace(/\s+/g, '-')}`}>
                        {pass.quality}
                      </span>
                    </div>
                    <span className="pass-sensor-name">{pass.sensor}</span>
                    <div className="pass-meta-row">
                      <span>{pass.agency}</span>
                      <span>{pass.passTime}</span>
                    </div>
                  </button>
                ))}
              </div>
            </div>
          </div>

          <div className="eo-right-col">
            <div className="ocean-card pass-detail-card">
              <div className="card-top-header">
                <div>
                  <h3>Sensor Profile & EO Agent Evidence</h3>
                  <span className="pass-sub-title">{activePassData.mission} • {activePassData.sensor}</span>
                </div>
                <span className="badge-provenance">{activePassData.agency}</span>
              </div>

              <div className="pass-specs-grid">
                <div className="spec-box">
                  <span className="spec-label">Data Provenance</span>
                  <strong className="spec-value">{activePassData.resolution}</strong>
                </div>
                <div className="spec-box">
                  <span className="spec-label">Cloud Cover</span>
                  <strong className="spec-value">{activePassData.cloudCover}</strong>
                </div>
                <div className="spec-box">
                  <span className="spec-label">Product Type</span>
                  <strong className="spec-value">{activePassData.spectralBands}</strong>
                </div>
                <div className="spec-box">
                  <span className="spec-label">Measured Channels</span>
                  <strong className="spec-value">{activePassData.primaryParameter}</strong>
                </div>
              </div>

              <div className="pass-analysis-box">
                <h4>Earth Observation Agent Assessment:</h4>
                <p>{activePassData.description}</p>
                {eoAgent?.warnings && eoAgent.warnings.length > 0 && (
                  <p style={{ color: '#d97706', marginTop: '0.5rem' }}>
                    <strong>Caveats:</strong> {eoAgent.warnings.join(' • ')}
                  </p>
                )}
              </div>

              {/* Real Agent Evidence Items */}
              <div className="spectral-bands-section">
                <h4>Traceable EO Evidence Items (Confidence & Quality)</h4>
                <div className="spectral-bar-list">
                  {(eoAgent?.evidence || []).map((ev, idx) => {
                    const pct = Math.round((ev.confidence || 0.8) * 100);
                    return (
                      <div key={`${ev.factor}-${idx}`} className="spectral-bar-item">
                        <div className="spectral-bar-labels">
                          <span>
                            {ev.factor.replace(/_/g, ' ').toUpperCase()}:{' '}
                            <strong>{ev.value !== null && ev.value !== undefined ? `${ev.value} ${ev.unit || ''}` : 'Unavailable'}</strong>
                          </span>
                          <strong>
                            {ev.quality} • Confidence {pct}%
                          </strong>
                        </div>
                        <div className="spectral-track">
                          <div
                            className="spectral-fill"
                            style={{
                              width: `${pct}%`,
                              background: pct >= 80 ? '#10b981' : pct >= 60 ? '#3b82f6' : '#f59e0b',
                            }}
                          />
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            </div>
          </div>
        </div>
      </section>

      {/* ANALYSIS INSPECTOR MODAL DIALOG */}
      {selectedProduct && (
        <div className="eo-modal-backdrop" onClick={() => setSelectedProduct(null)}>
          <div className="eo-modal-dialog" onClick={(e) => e.stopPropagation()}>
            <div className="eo-modal-header">
              <div>
                <span className="eo-modal-cat">{selectedProduct.category}</span>
                <h3 className="eo-modal-title">{selectedProduct.name} Remote Sensing Analysis</h3>
              </div>
              <button
                type="button"
                className="btn-close-modal"
                onClick={() => setSelectedProduct(null)}
                aria-label="Close modal"
              >
                ✕
              </button>
            </div>

            <div className="eo-modal-img" style={{ backgroundImage: `url(${selectedProduct.image})` }}>
              <div className="eo-modal-img-overlay" />
              <div className="eo-modal-val-box">
                <span>Measured Level:</span>
                <strong>{selectedProduct.value}</strong>
              </div>
              <div className="eo-modal-freshness-pill">
                <span>{selectedProduct.freshness}</span>
              </div>
            </div>

            <div className="eo-modal-body">
              <div className="eo-modal-interp-block">
                <h4>Short Interpretation</h4>
                <p>{selectedProduct.interpretation}</p>
              </div>

              <div className="eo-modal-desc-block">
                <h4>Scientific Description</h4>
                <p>{selectedProduct.description}</p>
              </div>

              <div className="eo-modal-specs-grid">
                <div className="spec-card">
                  <span className="spec-title">Coverage Grid</span>
                  <span className="spec-detail">{selectedProduct.location}</span>
                </div>
                <div className="spec-card">
                  <span className="spec-title">Observation Time</span>
                  <span className="spec-detail">{selectedProduct.observationTime}</span>
                </div>
                <div className="spec-card">
                  <span className="spec-title">Data Source</span>
                  <span className="spec-detail">{selectedProduct.source}</span>
                </div>
                <div className="spec-card">
                  <span className="spec-title">Radiometric Quality</span>
                  <span className="spec-detail">{selectedProduct.qaScore}</span>
                </div>
              </div>
            </div>

            <div className="eo-modal-footer">
              <button
                type="button"
                className="btn-modal-query"
                onClick={() => {
                  const pName = selectedProduct.name;
                  setSelectedProduct(null);
                  handleQueryAgent(pName);
                }}
              >
                <span>Ask OCEANIS About This Product →</span>
              </button>
              <button
                type="button"
                className="btn-modal-close"
                onClick={() => setSelectedProduct(null)}
              >
                Close Analysis
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

export default EarthObservationPage;
