import React, { useState, useEffect, useMemo } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useLocationContext } from '../../context/LocationContext';
import {
  assessGeospatialNavigationAgent,
  fetchNearbyZones,
  validateLocation,
  type GeospatialNavigationAgentAssessment,
  type NearbyZonesContract,
  type LocationValidationResult,
} from '../../services/api';
import './GeospatialPage.css';

interface MaritimeZone {
  name: string;
  limitNm: string;
  status: 'CLEAR' | 'CAUTION' | 'RESTRICTED';
  sovereignty: string;
  permittedActivities: string;
  currentVesselStatus: string;
}

export const GeospatialPage: React.FC = () => {
  const navigate = useNavigate();
  const { selectedLocation, activeValidation } = useLocationContext();

  const [vesselLat, setVesselLat] = useState<string>(
    String(activeValidation?.latitude ?? selectedLocation?.lat ?? 17.6868)
  );
  const [vesselLon, setVesselLon] = useState<string>(
    String(activeValidation?.longitude ?? selectedLocation?.lon ?? 83.2185)
  );
  const [navAssessment, setNavAssessment] = useState<GeospatialNavigationAgentAssessment | null>(null);
  const [nearbyZones, setNearbyZones] = useState<NearbyZonesContract | null>(null);
  const [pointValidation, setPointValidation] = useState<LocationValidationResult | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    const lat = activeValidation?.latitude ?? selectedLocation?.lat;
    const lon = activeValidation?.longitude ?? selectedLocation?.lon;
    if (lat !== undefined && lon !== undefined) {
      setVesselLat(String(lat));
      setVesselLon(String(lon));
      runSpatialCheck(lat, lon);
    }
  }, [selectedLocation.lat, selectedLocation.lon, activeValidation.latitude, activeValidation.longitude]);

  const runSpatialCheck = async (lat: number, lon: number) => {
    setIsLoading(true);
    setErrorMsg(null);
    try {
      const [agentRes, zonesRes, valRes] = await Promise.allSettled([
        assessGeospatialNavigationAgent({ latitude: lat, longitude: lon }),
        fetchNearbyZones(lat, lon, 250),
        validateLocation({ latitude: lat, longitude: lon }),
      ]);

      if (agentRes.status === 'fulfilled') {
        setNavAssessment(agentRes.value);
      }
      if (zonesRes.status === 'fulfilled') {
        setNearbyZones(zonesRes.value);
      }
      if (valRes.status === 'fulfilled') {
        setPointValidation(valRes.value);
      }
      if (agentRes.status === 'rejected' && zonesRes.status === 'rejected') {
        setErrorMsg(agentRes.reason?.message || 'Failed to compute PostGIS spatial clearance.');
      }
    } catch (err: any) {
      setErrorMsg(err?.message || 'Spatial evaluation failed.');
    } finally {
      setIsLoading(false);
    }
  };

  const handleComputeClearance = (e: React.FormEvent) => {
    e.preventDefault();
    const lat = parseFloat(vesselLat);
    const lon = parseFloat(vesselLon);
    if (isNaN(lat) || isNaN(lon) || lat < -90 || lat > 90 || lon < -180 || lon > 180) {
      setErrorMsg('Please enter valid latitude (-90 to 90) and longitude (-180 to 180) coordinates.');
      return;
    }
    runSpatialCheck(lat, lon);
  };

  const distToCoastKm = pointValidation?.distance_to_coast_km ?? activeValidation?.distance_to_coast_km ?? 0;
  const distToCoastNm = Number((distToCoastKm * 0.539957).toFixed(1));
  const isInland = pointValidation?.status === 'INLAND' || (!pointValidation?.is_coastal && !pointValidation?.is_marine && pointValidation !== null);

  const nearestPort = useMemo(() => {
    const portEntity = navAssessment?.nearby_entities?.find((e) => e.entity_type === 'PORT');
    if (portEntity) return portEntity;
    const rawPort = nearbyZones?.nearest_ports?.[0];
    if (rawPort) {
      return {
        name: rawPort.name,
        distance_km: rawPort.distance_km,
        distance_nautical_miles: rawPort.distance_km ? Number((rawPort.distance_km * 0.539957).toFixed(1)) : null,
        spatial_relation: 'NEARBY',
      };
    }
    return null;
  }, [navAssessment, nearbyZones]);

  const nearestRestricted = useMemo(() => {
    const rEntity = navAssessment?.zones?.find((z) => z.entity_type === 'RESTRICTED_ZONE');
    if (rEntity) return rEntity;
    const rawR = nearbyZones?.containing_restricted_zones?.[0] || nearbyZones?.nearby_restricted_zones?.[0];
    if (rawR) {
      return {
        name: rawR.name,
        zone_type: rawR.zone_type,
        distance_km: rawR.distance_km ?? 0,
        distance_nautical_miles: rawR.distance_km ? Number((rawR.distance_km * 0.539957).toFixed(1)) : 0,
        spatial_relation: nearbyZones?.in_restricted_zone ? 'CONTAINS' : 'NEARBY',
        authority: rawR.authority,
        description: rawR.description,
      };
    }
    return null;
  }, [navAssessment, nearbyZones]);

  const zones = useMemo<MaritimeZone[]>(() => {
    const list: MaritimeZone[] = [
      {
        name: '12 NM Territorial Sea Limit',
        limitNm: '0 - 12 NM from Baseline',
        status: isInland ? 'CAUTION' : 'CLEAR',
        sovereignty: 'Sovereign Waters (UNCLOS 12 NM Limit)',
        permittedActivities: 'Coastal fishing, commercial transit, port approach',
        currentVesselStatus: isInland
          ? `Position is Inland (~${distToCoastKm.toFixed(1)} km from coast)`
          : distToCoastNm <= 12.0
          ? `Active Position: ${distToCoastNm} NM from coast (Inside 12 NM Territorial Sea)`
          : `Active Position: ${distToCoastNm} NM offshore (Beyond 12 NM limit)`,
      },
      {
        name: '200 NM Exclusive Economic Zone (EEZ)',
        limitNm: '12 - 200 NM from Baseline',
        status: isInland ? 'CAUTION' : 'CLEAR',
        sovereignty: 'Sovereign rights over marine living & non-living resources',
        permittedActivities: 'Registered domestic vessels, offshore operations',
        currentVesselStatus: isInland
          ? 'Not applicable (Inland Coordinate)'
          : distToCoastNm <= 200.0
          ? `Inside Indian EEZ (${(200.0 - distToCoastNm).toFixed(1)} NM margin to outer EEZ boundary)`
          : 'Outside 200 NM EEZ boundary',
      },
    ];

    // Append real PostGIS restricted & protected zones from backend
    const backendZones = navAssessment?.zones || [];
    backendZones.forEach((z) => {
      const distNm =
        z.distance_nautical_miles !== null && z.distance_nautical_miles !== undefined
          ? z.distance_nautical_miles
          : z.distance_km !== null && z.distance_km !== undefined
          ? Number((z.distance_km * 0.539957).toFixed(1))
          : null;
      const isInside = z.spatial_relation === 'CONTAINS' || z.spatial_relation === 'INSIDE';
      list.push({
        name: `${z.name} (${z.entity_type.replace('_', ' ')})`,
        limitNm: distNm !== null ? `${distNm} NM (${z.spatial_relation})` : z.spatial_relation,
        status: isInside
          ? 'RESTRICTED'
          : z.entity_type === 'RESTRICTED_ZONE' && distNm !== null && distNm < 10
          ? 'RESTRICTED'
          : 'CAUTION',
        sovereignty: z.authority || 'Indian Coast Guard / Maritime Authority (PostGIS Registry)',
        permittedActivities: z.description || (z.entity_type === 'RESTRICTED_ZONE' ? 'Restricted corridor — verify NOTAM/NTM' : 'Regulated marine sanctuary'),
        currentVesselStatus: isInside
          ? `⚠️ INSIDE ${z.entity_type}: Immediate clearance action required`
          : distNm !== null
          ? `Clearance Distance: ${distNm} NM (${z.spatial_relation})`
          : `Relation: ${z.spatial_relation}`,
      });
    });

    return list;
  }, [isInland, distToCoastKm, distToCoastNm, navAssessment]);

  const handleQueryGeospatialAgent = () => {
    navigate('/ask-oceanis', {
      state: {
        initialQuery: `Perform PostGIS boundary clearance check for position ${vesselLat}°N, ${vesselLon}°E against 12NM territorial sea, protected zones, and restricted corridors.`,
      },
    });
  };

  const spatialStatus = isInland ? 'INLAND_BLOCKED' : navAssessment?.spatial_status || 'CLEAR';

  return (
    <div className="ocean-page-container">
      {/* Header Banner */}
      <header className="page-header-banner">
        <div className="page-header-main">
          <div className="page-breadcrumbs">
            <Link to="/" className="page-breadcrumb-crumb">Home</Link>
            <span className="page-breadcrumb-sep">/</span>
            <span className="page-breadcrumb-current">Geo-Spatial & Navigation</span>
          </div>
          <h1 className="page-title">
            Geo-Spatial Maritime Boundaries & Navigation Intelligence
            <span className="page-title-badge badge-agent">
              {isLoading ? 'Querying PostGIS...' : `Status: ${spatialStatus}`}
            </span>
          </h1>
          <p className="page-subtitle">
            Live PostGIS spatial engine evaluating UNCLOS 12NM/200NM maritime limits, coastal refuge ports, marine protected areas, and naval restricted zones.
          </p>
        </div>
        <div className="page-header-actions">
          <button
            type="button"
            className="btn-page-action primary"
            onClick={handleQueryGeospatialAgent}
          >
            <span>Query Geospatial Agent</span>
          </button>
        </div>
      </header>

      {errorMsg && (
        <div className="ocean-card" style={{ borderLeft: '4px solid #dc2626', marginBottom: '1rem', padding: '1rem' }}>
          <strong>Spatial Validation Error:</strong> {errorMsg}
        </div>
      )}

      {/* Main Grid */}
      <div className="geospatial-layout-grid">
        {/* Left Column: Interactive PostGIS Boundary Clearance Checker */}
        <div className="geo-left-col">
          <div className="ocean-card geo-calc-card">
            <div className="card-top-header">
              <h3>PostGIS Point-in-Polygon Clearance Checker</h3>
              <span className="badge-provenance">EPSG:4326 PostGIS</span>
            </div>
            <p className="card-desc">
              Input coordinates or vessel waypoint to evaluate real PostGIS boundary containment, nearest port refuge, and geodesic distance to restricted zones.
            </p>

            <form onSubmit={handleComputeClearance} className="geo-calc-form">
              <div className="coord-inputs-row">
                <div className="coord-field">
                  <label>Latitude (° N)</label>
                  <input
                    type="text"
                    value={vesselLat}
                    onChange={(e) => setVesselLat(e.target.value)}
                    className="coord-input"
                    placeholder="e.g. 17.6868"
                  />
                </div>
                <div className="coord-field">
                  <label>Longitude (° E)</label>
                  <input
                    type="text"
                    value={vesselLon}
                    onChange={(e) => setVesselLon(e.target.value)}
                    className="coord-input"
                    placeholder="e.g. 83.2185"
                  />
                </div>
              </div>

              <button type="submit" className="btn-compute-geo" disabled={isLoading}>
                {isLoading ? 'Computing PostGIS Clearance...' : 'Compute Spatial Clearance'}
              </button>
            </form>

            <div className="clearance-result-box">
              <div className="clearance-header">
                <strong>Spatial Clearance Summary:</strong>
                <span className={`clearance-tag ${spatialStatus === 'CLEAR' ? 'valid' : ''}`}>
                  {spatialStatus} ({navAssessment?.geofence_status || 'EVALUATED'})
                </span>
              </div>
              <div className="clearance-metrics">
                <div className="c-metric">
                  <span className="c-label">Distance to Coastline:</span>
                  <span className="c-val">
                    {distToCoastNm} NM ({distToCoastKm.toFixed(1)} km) — {isInland ? 'Inland' : distToCoastNm <= 12 ? 'Inside 12 NM' : 'Offshore'}
                  </span>
                </div>
                <div className="c-metric">
                  <span className="c-label">Nearest Safe Port:</span>
                  <span className="c-val">
                    {nearestPort
                      ? `${nearestPort.name} (${nearestPort.distance_nautical_miles ?? Number(((nearestPort.distance_km || 0) * 0.539957).toFixed(1))} NM)`
                      : 'Unavailable'}
                  </span>
                </div>
                <div className="c-metric">
                  <span className="c-label">Restricted Zone Proximity:</span>
                  <span className="c-val text-success">
                    {nearestRestricted
                      ? `${nearestRestricted.name}: ${nearestRestricted.distance_nautical_miles ?? Number(((nearestRestricted.distance_km || 0) * 0.539957).toFixed(1))} NM (${nearestRestricted.spatial_relation})`
                      : 'No restricted zones within 250 km'}
                  </span>
                </div>
                <div className="c-metric">
                  <span className="c-label">Agent Recommendation:</span>
                  <span className="c-val">{navAssessment?.recommendation || pointValidation?.reason || 'Standard coastal watch'}</span>
                </div>
              </div>
            </div>
          </div>
        </div>

        {/* Right Column: PostGIS Maritime Zones Directory */}
        <div className="geo-right-col">
          <div className="ocean-card geo-zones-card">
            <div className="card-top-header">
              <h3>PostGIS Maritime Zones & Restriction Corridors</h3>
              <span className="badge-source">PostGIS Spatial Registry</span>
            </div>

            <div className="zones-list">
              {zones.map((zone, idx) => (
                <div key={`${zone.name}-${idx}`} className="zone-card-item">
                  <div className="zone-header">
                    <strong className="zone-title">{zone.name}</strong>
                    <span className={`zone-status-badge status-${zone.status.toLowerCase()}`}>
                      {zone.status}
                    </span>
                  </div>
                  <div className="zone-limit-tag">Proximity / Limit: {zone.limitNm}</div>
                  <p className="zone-sovereignty"><strong>Authority:</strong> {zone.sovereignty}</p>
                  <p className="zone-activities"><strong>Details:</strong> {zone.permittedActivities}</p>
                  <div className="zone-vessel-note">
                    <span>🧭 {zone.currentVesselStatus}</span>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};

export default GeospatialPage;
