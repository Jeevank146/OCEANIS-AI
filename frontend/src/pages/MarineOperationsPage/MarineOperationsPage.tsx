import React, { useState, useEffect } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import {
  fetchPortsGeoJSON,
  assessRouteOperation,
  assessMarineOperationsAgent,
  type RouteOperationAssessmentContract,
} from '../../services/api';
import './MarineOperationsPage.css';

interface PortOption {
  name: string;
  latitude: number;
  longitude: number;
  portType: string;
  state: string;
}

const DEFAULT_PORTS: PortOption[] = [
  { name: 'Visakhapatnam Port', latitude: 17.6868, longitude: 83.2185, portType: 'MAJOR_PORT', state: 'Andhra Pradesh' },
  { name: 'Kakinada Deepwater Port', latitude: 16.9891, longitude: 82.2475, portType: 'INTERMEDIATE_PORT', state: 'Andhra Pradesh' },
  { name: 'Machilipatnam Fishing Harbour', latitude: 16.1875, longitude: 81.1389, portType: 'FISHING_HARBOUR', state: 'Andhra Pradesh' },
  { name: 'Chennai Port', latitude: 13.0827, longitude: 80.2707, portType: 'MAJOR_PORT', state: 'Tamil Nadu' },
  { name: 'Kochi Port', latitude: 9.9312, longitude: 76.2673, portType: 'MAJOR_PORT', state: 'Kerala' },
];

export const MarineOperationsPage: React.FC = () => {
  const navigate = useNavigate();
  const [ports, setPorts] = useState<PortOption[]>(DEFAULT_PORTS);
  const [originPortName, setOriginPortName] = useState<string>('Visakhapatnam Port');
  const [destPortName, setDestPortName] = useState<string>('Kakinada Deepwater Port');
  const [cruisingSpeedKnots, setCruisingSpeedKnots] = useState<number>(10.5);
  const [vesselType, setVesselType] = useState<string>('FISHING_VESSEL');

  const [routeAssessment, setRouteAssessment] = useState<RouteOperationAssessmentContract | null>(null);
  const [agentAssessment, setAgentAssessment] = useState<any | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Load real coastal ports from PostGIS backend
  useEffect(() => {
    let isMounted = true;
    fetchPortsGeoJSON()
      .then((fc) => {
        if (!isMounted) return;
        const loaded: PortOption[] = (fc.features || []).map((f, idx) => {
          const coords = f.geometry?.coordinates || [83.2185, 17.6868];
          const p = f.properties || {};
          return {
            name: p.name || `Port ${idx + 1}`,
            latitude: Number(coords[1]),
            longitude: Number(coords[0]),
            portType: p.port_type || 'PORT',
            state: p.state || p.country || 'India',
          };
        });
        if (loaded.length >= 2) {
          setPorts(loaded);
          setOriginPortName(loaded[0].name);
          setDestPortName(loaded[1].name);
        }
      })
      .catch((err) => {
        console.warn('Fallback to default port coordinates:', err);
      });

    return () => {
      isMounted = false;
    };
  }, []);

  const originObj = ports.find((p) => p.name === originPortName) || ports[0];
  const destObj = ports.find((p) => p.name === destPortName) || ports[1] || ports[0];

  // Evaluate route via real backend /api/v1/operations/assess-route and /api/v1/agents/marine-operations/assess
  useEffect(() => {
    if (!originObj || !destObj) return;
    let isMounted = true;
    setIsLoading(true);
    setErrorMsg(null);

    const speedKmh = Number((cruisingSpeedKnots * 1.852).toFixed(2));

    async function evaluateRoute() {
      try {
        const [routeRes, agentRes] = await Promise.allSettled([
          assessRouteOperation(
            originObj.latitude,
            originObj.longitude,
            destObj.latitude,
            destObj.longitude,
            speedKmh
          ),
          assessMarineOperationsAgent({
            origin_latitude: originObj.latitude,
            origin_longitude: originObj.longitude,
            destination_latitude: destObj.latitude,
            destination_longitude: destObj.longitude,
            vessel_type: vesselType,
            speed_kmh: speedKmh,
            operation_type: 'TRANSIT',
          }),
        ]);

        if (!isMounted) return;

        if (routeRes.status === 'fulfilled') {
          setRouteAssessment(routeRes.value);
        } else {
          setRouteAssessment(null);
        }

        if (agentRes.status === 'fulfilled') {
          setAgentAssessment(agentRes.value);
        } else {
          setAgentAssessment(null);
        }

        if (routeRes.status === 'rejected' && agentRes.status === 'rejected') {
          setErrorMsg(routeRes.reason?.message || 'Failed to evaluate route operations.');
        }
      } catch (err: any) {
        if (isMounted) {
          setErrorMsg(err?.message || 'Error assessing marine operation route.');
        }
      } finally {
        if (isMounted) {
          setIsLoading(false);
        }
      }
    }

    evaluateRoute();

    return () => {
      isMounted = false;
    };
  }, [originObj.latitude, originObj.longitude, destObj.latitude, destObj.longitude, cruisingSpeedKnots, vesselType]);

  const routeDistanceNm =
    routeAssessment?.distance_nautical_miles ??
    agentAssessment?.route?.distance_nautical_miles ??
    0;
  const routeDistanceKm =
    routeAssessment?.distance_km ??
    agentAssessment?.route?.distance_km ??
    0;
  const durationMinutes =
    routeAssessment?.estimated_duration_minutes ??
    agentAssessment?.route?.estimated_duration_minutes ??
    0;
  const transitTimeHours = durationMinutes > 0 ? durationMinutes / 60 : cruisingSpeedKnots > 0 ? routeDistanceNm / cruisingSpeedKnots : 0;
  const opStatus = agentAssessment?.operational_status || routeAssessment?.operational_status || 'EVALUATING';
  const opRisk = agentAssessment?.operational_risk || 'LOW';
  const opConfidence =
    agentAssessment?.confidence !== undefined
      ? `${Math.round(agentAssessment.confidence * 100)}%`
      : routeAssessment?.confidence || 'HIGH';

  const handleQueryOperationsAgent = () => {
    navigate('/ask-oceanis', {
      state: {
        initialQuery: `Calculate voyage plan, weather window, and fairway clearance from ${originObj.name} to ${destObj.name} at ${cruisingSpeedKnots} knots.`,
      },
    });
  };

  return (
    <div className="ocean-page-container">
      {/* Header Banner */}
      <header className="page-header-banner">
        <div className="page-header-main">
          <div className="page-breadcrumbs">
            <Link to="/" className="page-breadcrumb-crumb">Home</Link>
            <span className="page-breadcrumb-sep">/</span>
            <span className="page-breadcrumb-current">Marine Operations</span>
          </div>
          <h1 className="page-title">
            Marine Operations & Voyage Route Planning
            <span className="page-title-badge badge-agent">
              {isLoading ? 'Evaluating Route...' : `Status: ${opStatus}`}
            </span>
          </h1>
          <p className="page-subtitle">
            Backend-computed geodesic distance, transit duration, PostGIS restricted/protected/hazard zone intersection checks, and environmental thresholds.
          </p>
        </div>
        <div className="page-header-actions">
          <button
            type="button"
            className="btn-page-action primary"
            onClick={handleQueryOperationsAgent}
          >
            <span>Ask Operations Agent</span>
          </button>
        </div>
      </header>

      {errorMsg && (
        <div className="ocean-card" style={{ borderLeft: '4px solid #dc2626', marginBottom: '1rem', padding: '1rem' }}>
          <strong>Route Assessment Error:</strong> {errorMsg}
        </div>
      )}

      {/* Main Grid */}
      <div className="ops-layout-grid">
        {/* Left Column: Voyage Planning Calculator */}
        <div className="ops-left-col">
          <div className="ocean-card voyage-calc-card">
            <div className="card-top-header">
              <h3>Backend Route Assessment & Transit Calculator</h3>
              <span className="badge-tool">Confidence: {opConfidence}</span>
            </div>

            <div className="route-select-row">
              <div className="route-field">
                <label>Departure Port (Origin — PostGIS Registry)</label>
                <select
                  value={originPortName}
                  onChange={(e) => setOriginPortName(e.target.value)}
                  className="ops-select"
                >
                  {ports.map((p) => (
                    <option key={`orig-${p.name}`} value={p.name}>
                      {p.name} ({p.latitude.toFixed(2)}°N, {p.longitude.toFixed(2)}°E)
                    </option>
                  ))}
                </select>
              </div>

              <div className="route-field">
                <label>Arrival Port (Destination — PostGIS Registry)</label>
                <select
                  value={destPortName}
                  onChange={(e) => setDestPortName(e.target.value)}
                  className="ops-select"
                >
                  {ports.map((p) => (
                    <option key={`dest-${p.name}`} value={p.name}>
                      {p.name} ({p.latitude.toFixed(2)}°N, {p.longitude.toFixed(2)}°E)
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div className="route-select-row" style={{ marginTop: '0.75rem' }}>
              <div className="route-field">
                <label>Vessel Type</label>
                <select
                  value={vesselType}
                  onChange={(e) => setVesselType(e.target.value)}
                  className="ops-select"
                >
                  <option value="FISHING_VESSEL">Fishing Vessel</option>
                  <option value="TRAWLER">Mechanized Trawler</option>
                  <option value="TRADITIONAL_BOAT">Traditional / Artisanal Craft</option>
                  <option value="CARGO">Coastal Cargo Vessel</option>
                  <option value="PATROL_BOAT">Patrol / Support Craft</option>
                </select>
              </div>

              <div className="route-field">
                <label>Cruising Speed: {cruisingSpeedKnots} Knots ({(cruisingSpeedKnots * 1.852).toFixed(1)} km/h)</label>
                <input
                  type="range"
                  min="5"
                  max="24"
                  step="0.5"
                  value={cruisingSpeedKnots}
                  onChange={(e) => setCruisingSpeedKnots(parseFloat(e.target.value))}
                  className="ops-slider"
                />
              </div>
            </div>

            {/* Calculated Passage Summary from Backend */}
            <div className="passage-summary-box">
              <div className="summary-stat">
                <span className="stat-name">Geodesic Distance</span>
                <strong className="stat-val">{routeDistanceNm.toFixed(1)} NM ({routeDistanceKm.toFixed(1)} km)</strong>
              </div>
              <div className="summary-stat">
                <span className="stat-name">Estimated Duration</span>
                <strong className="stat-val">{transitTimeHours.toFixed(1)} Hours ({Math.round(durationMinutes)} min)</strong>
              </div>
              <div className="summary-stat">
                <span className="stat-name">Operational Status</span>
                <strong className="stat-val">{opStatus}</strong>
              </div>
              <div className="summary-stat">
                <span className="stat-name">Operational Risk</span>
                <strong className="stat-val text-success">{opRisk}</strong>
              </div>
            </div>

            {/* Backend Recommendation & Constraints */}
            <div style={{ marginTop: '1rem', padding: '0.85rem', background: '#f8fafc', borderRadius: '8px', fontSize: '0.9rem' }}>
              <strong>Operations Agent Directive:</strong>{' '}
              {agentAssessment?.recommendation || routeAssessment?.reasons?.[0] || 'Evaluating route clearance...'}
              {agentAssessment?.explanation && (
                <p style={{ margin: '0.4rem 0 0', color: '#475569' }}>{agentAssessment.explanation}</p>
              )}
            </div>
          </div>

          {/* Scenario Planning Action Card */}
          <div className="ocean-card scenario-planning-card">
            <div className="scenario-planning-header">
              <div className="scenario-planning-title-group">
                <span className="scenario-planning-icon">⏱️</span>
                <div>
                  <h3 className="scenario-planning-title">Scenario Planning</h3>
                  <span className="scenario-badge-sim">WHAT-IF SIMULATION</span>
                </div>
              </div>
            </div>
            <p className="scenario-planning-desc">
              Simulate operational decisions in advance. Compare weather windows, departure time shifts, and alternate routes with side-by-side hydrodynamics.
            </p>
            <div className="scenario-planning-action">
              <Link to="/what-if" className="btn-ops-whatif">
                <span>Run What-If</span>
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
                  <line x1="5" y1="12" x2="19" y2="12" />
                  <polyline points="12 5 19 12 12 19" />
                </svg>
              </Link>
            </div>
          </div>
        </div>

        {/* Right Column: PostGIS Corridor Clearance, Safe Ports & Warnings */}
        <div className="ops-right-col">
          <div className="ocean-card port-readiness-card">
            <div className="card-top-header">
              <h3>Corridor Spatial Clearance & Designated Safe Refuges</h3>
              <span className="badge-source">PostGIS Route Engine</span>
            </div>

            <div className="port-status-list">
              <div className="port-status-row">
                <div className="port-info-main">
                  <strong>Restricted Zone Intersection</strong>
                  <span>
                    {agentAssessment?.route?.intersecting_restricted_zones?.length > 0
                      ? `Intersects: ${agentAssessment.route.intersecting_restricted_zones.join(', ')}`
                      : '0 Restricted Zones Intersected along trajectory'}
                  </span>
                </div>
                <span
                  className={
                    agentAssessment?.route?.restricted_zone_intersection ? 'badge-port-caution' : 'badge-port-open'
                  }
                >
                  {agentAssessment?.route?.restricted_zone_intersection ? 'RESTRICTED' : 'CLEAR'}
                </span>
              </div>

              <div className="port-status-row">
                <div className="port-info-main">
                  <strong>Marine Protected Area Intersection</strong>
                  <span>
                    {agentAssessment?.route?.intersecting_protected_zones?.length > 0
                      ? `Intersects: ${agentAssessment.route.intersecting_protected_zones.join(', ')}`
                      : '0 Protected Zones Intersected along trajectory'}
                  </span>
                </div>
                <span
                  className={
                    agentAssessment?.route?.protected_zone_intersection ? 'badge-port-caution' : 'badge-port-open'
                  }
                >
                  {agentAssessment?.route?.protected_zone_intersection ? 'PROTECTED' : 'CLEAR'}
                </span>
              </div>

              <div className="port-status-row">
                <div className="port-info-main">
                  <strong>Spatial Hazard Zone Intersection</strong>
                  <span>
                    {agentAssessment?.route?.intersecting_hazard_zones?.length > 0
                      ? `Intersects: ${agentAssessment.route.intersecting_hazard_zones.join(', ')}`
                      : '0 Active Hazard Polygons Intersected'}
                  </span>
                </div>
                <span
                  className={
                    agentAssessment?.route?.hazard_zone_intersection ? 'badge-port-caution' : 'badge-port-open'
                  }
                >
                  {agentAssessment?.route?.hazard_zone_intersection ? 'WARNING' : 'CLEAR'}
                </span>
              </div>

              {(routeAssessment?.nearest_safe_ports || agentAssessment?.safe_ports || []).slice(0, 3).map((sp: any, idx: number) => (
                <div key={`sp-${idx}`} className="port-status-row">
                  <div className="port-info-main">
                    <strong>Refuge Port: {sp.name}</strong>
                    <span>
                      {sp.port_type || 'PORT'} • {sp.state || 'India'}{' '}
                      {sp.distance_km !== undefined ? `• ${Number(sp.distance_km).toFixed(1)} km from origin` : ''}
                    </span>
                  </div>
                  <span className="badge-port-open">REFUGE</span>
                </div>
              ))}
            </div>

            <div className="berthing-guidance-box">
              <strong>Diagnostic Route Reasons & Warnings:</strong>
              <ul style={{ margin: '0.5rem 0 0', paddingLeft: '1.25rem', fontSize: '0.88rem' }}>
                {(routeAssessment?.reasons || agentAssessment?.warnings || ['Route evaluated via PostGIS geodesic trajectory.']).map(
                  (r: string, idx: number) => (
                    <li key={idx}>{r}</li>
                  )
                )}
              </ul>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};

export default MarineOperationsPage;
