import logging
import pytest
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch
from fastapi.testclient import TestClient
from database import SessionLocal
from main import app
from models.earth_observation import EarthObservation
from models.geospatial import ProtectedZone, RestrictedZone
from schemas.location import ResolvedLocation, LocationValidationResult
from services.location import LocationService
from services.marine_data import MarineDataService
from services.geospatial import GeoSpatialService
from services.navigation import NavigationService
from services.spatial_layers import SpatialLayersService
from orchestrator.orchestrator import AgentOrchestrator
from orchestrator.schemas import OrchestrationQuery


def test_resolved_location_schema_and_factory():
    # 1. Test direct schema initialization
    res = ResolvedLocation(
        name="Kakinada Offshore",
        display_name="Kakinada Offshore Sector, Andhra Pradesh, India",
        latitude=16.9890,
        longitude=82.2474,
        is_coastal=True,
        coastal_status="COASTAL",
        resolution_source="COORDINATE_INPUT",
        requested_latitude=16.9890,
        requested_longitude=82.2474,
        source_grid_latitude=16.9890,
        source_grid_longitude=82.2474,
    )
    assert res.latitude == 16.9890
    assert res.longitude == 82.2474
    assert res.coastal_status == "COASTAL"
    assert res.is_coastal is True
    assert res.source_grid_latitude == 16.9890

    # 2. Test LocationService.resolve_location with coordinates
    res_loc = LocationService.resolve_location(
        latitude=17.6868,
        longitude=83.2185,
        display_name="Visakhapatnam Harbor",
    )
    assert isinstance(res_loc, ResolvedLocation)
    assert res_loc.latitude == 17.6868
    assert res_loc.longitude == 83.2185
    assert res_loc.is_coastal is True
    assert res_loc.coastal_status in ["COASTAL", "OFFSHORE"]
    assert res_loc.requested_latitude == 17.6868
    assert res_loc.requested_longitude == 83.2185

    # 3. Test LocationService coordinate geocode resolution
    res_search = LocationService.resolve_location(latitude=12.9141, longitude=74.8560, display_name="Mangalore Port")
    assert isinstance(res_search, ResolvedLocation)
    assert res_search.is_coastal is True
    assert res_search.latitude > 12.0
    assert res_search.longitude > 74.0


def test_multi_location_spatial_independence():
    # Verify that different coordinates yield completely independent resolved locations
    loc_chennai = LocationService.resolve_location(latitude=13.0827, longitude=80.2707, display_name="Chennai Coast")
    loc_mumbai = LocationService.resolve_location(latitude=18.9220, longitude=72.8347, display_name="Mumbai Port")
    loc_paradip = LocationService.resolve_location(latitude=20.2600, longitude=86.6700, display_name="Paradip Port")

    # Verify coordinate isolation
    assert abs(loc_chennai.latitude - 13.0827) < 1e-4
    assert abs(loc_chennai.longitude - 80.2707) < 1e-4

    assert abs(loc_mumbai.latitude - 18.9220) < 1e-4
    assert abs(loc_mumbai.longitude - 72.8347) < 1e-4

    assert abs(loc_paradip.latitude - 20.2600) < 1e-4
    assert abs(loc_paradip.longitude - 86.6700) < 1e-4

    # Marine contexts should match regional maritime sectors
    assert "Bay of Bengal" in loc_chennai.marine_context or "Coromandel" in loc_chennai.marine_context or "Chennai" in loc_chennai.name
    assert "Arabian Sea" in loc_mumbai.marine_context or "Konkan" in loc_mumbai.marine_context or "Mumbai" in loc_mumbai.name
    assert "Bay of Bengal" in loc_paradip.marine_context or "Odisha" in loc_paradip.marine_context or "Paradip" in loc_paradip.name


def test_inland_location_classification_and_blocking():
    # Test an inland location far from coast (e.g. Hyderabad / New Delhi)
    hyderabad_lat = 17.3850
    hyderabad_lon = 78.4867

    # 1. Location validation must mark it as inland
    val = LocationService.validate_coordinates(hyderabad_lat, hyderabad_lon, custom_name="Hyderabad City")
    assert val.is_coastal is False
    assert val.coastal_status == "INLAND"
    assert val.distance_to_coast_km > 50.0

    # 2. Location resolution must reflect INLAND status
    resolved = LocationService.resolve_location(latitude=hyderabad_lat, longitude=hyderabad_lon)
    assert resolved.is_coastal is False
    assert resolved.coastal_status == "INLAND"

    # 3. Marine data service must block ocean/wave data for inland coordinates
    db = SessionLocal()
    try:
        service = MarineDataService()
        result = service.fetch_marine_intelligence(
            db=db,
            latitude=hyderabad_lat,
            longitude=hyderabad_lon,
            location_name="Hyderabad City",
        )
        assert result.is_coastal is False
        assert len(result.records) == 0
        assert any("inland" in w.lower() or "50km" in w.lower() for w in result.warnings)
    finally:
        db.close()


def test_offshore_coordinate_validation():
    # Deep Bay of Bengal offshore coordinate (200km offshore)
    offshore_lat = 15.0000
    offshore_lon = 87.0000

    val = LocationService.validate_coordinates(offshore_lat, offshore_lon)
    assert val.is_coastal is True
    assert val.coastal_status in ["OFFSHORE", "COASTAL"]
    assert "Bay of Bengal" in val.marine_context or "Marine" in val.marine_context

    resolved = LocationService.resolve_location(latitude=offshore_lat, longitude=offshore_lon)
    assert resolved.is_coastal is True
    assert resolved.coastal_status in ["OFFSHORE", "COASTAL"]


def test_spatial_cache_isolation():
    # Verify that cache lookup for Location A (e.g. Visakhapatnam) does not collide with Location B (e.g. Kakinada ~150km away)
    db = SessionLocal()
    try:
        service = MarineDataService()
        
        # Vizag coordinates
        vizag_lat, vizag_lon = 17.6868, 83.2185
        # Kakinada coordinates
        kak_lat, kak_lon = 16.9890, 82.2474

        now = datetime.now(timezone.utc)
        cached_vizag = service._check_database_cache(db, vizag_lat, vizag_lon, current_time=now)
        cached_kak = service._check_database_cache(db, kak_lat, kak_lon, current_time=now)

        # For any records found, check that coordinate bounding box was respected
        for r in (cached_vizag or []):
            assert abs(r.latitude - vizag_lat) <= 0.08
            assert abs(r.longitude - vizag_lon) <= 0.08

        for r in (cached_kak or []):
            assert abs(r.latitude - kak_lat) <= 0.08
            assert abs(r.longitude - kak_lon) <= 0.08
    finally:
        db.close()


def test_dynamic_navigation_route_assessment():
    db = SessionLocal()
    try:
        nav_service = NavigationService()
        
        # Dynamic passage from Visakhapatnam to Paradip Port
        origin_lat, origin_lon = 17.6868, 83.2185
        dest_lat, dest_lon = 20.2600, 86.6700

        assessment = nav_service.assess_route(
            db=db,
            origin_lat=origin_lat,
            origin_lon=origin_lon,
            dest_lat=dest_lat,
            dest_lon=dest_lon,
        )

        assert assessment is not None
        assert assessment["distance_km"] > 0
        assert assessment["origin"]["latitude"] == origin_lat
        assert assessment["destination"]["latitude"] == dest_lat
        assert "navigation_status" in assessment
        assert "reasons" in assessment
    finally:
        db.close()


def test_dynamic_orchestrator_location_context():
    db = SessionLocal()
    try:
        orchestrator = AgentOrchestrator()

        # 1. User passes explicit coordinates for Chennai
        query_chennai = OrchestrationQuery(
            query="Can I go fishing tomorrow morning?",
            latitude=13.0827,
            longitude=80.2707,
            location_name="Chennai Coast",
        )

        response_chennai = orchestrator.orchestrate(db=db, query=query_chennai)
        assert response_chennai.location is not None
        assert abs(response_chennai.location["latitude"] - 13.0827) < 1e-4
        assert abs(response_chennai.location["longitude"] - 80.2707) < 1e-4

        # 2. User passes explicit coordinates for Mumbai
        query_mumbai = OrchestrationQuery(
            query="Is it safe for a trawler operation today?",
            latitude=18.9220,
            longitude=72.8347,
            location_name="Mumbai Harbor",
        )

        response_mumbai = orchestrator.orchestrate(db=db, query=query_mumbai)
        assert response_mumbai.location is not None
        assert abs(response_mumbai.location["latitude"] - 18.9220) < 1e-4
        assert abs(response_mumbai.location["longitude"] - 72.8347) < 1e-4

        # Verify that agents received and executed against the specific user coordinates
        assert len(response_chennai.agent_contributions) > 0
        assert len(response_mumbai.agent_contributions) > 0
    finally:
        db.close()


def test_geospatial_nearby_ports_and_hazard_queries():
    db = SessionLocal()
    try:
        geo = GeoSpatialService()
        
        # Query nearby ports around Cochin (Kochi)
        kochi_lat, kochi_lon = 9.9312, 76.2673
        ports = geo.get_nearby_ports(db, kochi_lat, kochi_lon, radius_km=150.0)
        
        assert isinstance(ports, list)
        if len(ports) > 0:
            for p in ports:
                assert "name" in p
                assert "distance_km" in p
                assert p["distance_km"] <= 150.0
    finally:
        db.close()


def test_geospatial_list_methods_and_unbounded_endpoints():
    """Verify GeoSpatialService.get_ports, get_restricted_zones, get_protected_zones and API list/geojson routes."""
    db = SessionLocal()
    try:
        ports = GeoSpatialService.get_ports(db=db, active_only=True)
        assert isinstance(ports, list)
        for p in ports:
            assert {"id", "name", "port_type", "latitude", "longitude", "location_geojson", "distance_km"}.issubset(p.keys())
            assert p["distance_km"] is None

        if ports and ports[0].get("state"):
            target_state = ports[0]["state"]
            filtered_ports = GeoSpatialService.get_ports(db=db, state=target_state.lower(), active_only=True)
            assert len(filtered_ports) >= 1
            assert all((fp.get("state") or "").lower() == target_state.lower() for fp in filtered_ports)

        restricted = GeoSpatialService.get_restricted_zones(db=db, active_only=True)
        assert isinstance(restricted, list)
        for rz in restricted:
            assert {"id", "name", "zone_type", "geometry_geojson", "distance_km"}.issubset(rz.keys())
            assert rz["distance_km"] is None

        protected = GeoSpatialService.get_protected_zones(db=db, active_only=True)
        assert isinstance(protected, list)
        for pz in protected:
            assert {"id", "name", "zone_type", "geometry_geojson", "distance_km"}.issubset(pz.keys())
            assert pz["distance_km"] is None
    finally:
        db.close()

    client = TestClient(app)
    for path in (
        "/api/v1/geospatial/ports",
        "/api/v1/geospatial/ports?format=list",
        "/api/v1/geospatial/restricted-zones",
        "/api/v1/geospatial/restricted-zones?format=list",
        "/api/v1/geospatial/protected-zones",
        "/api/v1/geospatial/protected-zones?format=list",
    ):
        resp = client.get(path)
        assert resp.status_code == 200, f"{path} failed with {resp.status_code}: {resp.text}"
        payload = resp.json()
        if "format=list" in path:
            assert isinstance(payload, list)
        else:
            assert payload.get("type") == "FeatureCollection"
            assert isinstance(payload.get("features"), list)


def test_geospatial_list_methods_empty_db_and_error_handling(caplog):
    """Verify empty DB returns [] safely and DB errors are logged and raised (never silently swallowed)."""
    empty_db = MagicMock()
    empty_query = empty_db.query.return_value
    empty_query.filter.return_value = empty_query
    empty_query.order_by.return_value = empty_query
    empty_query.all.return_value = []

    assert GeoSpatialService.get_ports(empty_db) == []
    assert GeoSpatialService.get_restricted_zones(empty_db) == []
    assert GeoSpatialService.get_protected_zones(empty_db) == []

    with patch.object(SpatialLayersService, "ensure_reference_spatial_data", return_value=True):
        ports_fc = SpatialLayersService.get_ports_geojson(empty_db)
        rz_fc = SpatialLayersService.get_restricted_zones_geojson(empty_db)
        pz_fc = SpatialLayersService.get_protected_zones_geojson(empty_db)
        assert ports_fc["type"] == "FeatureCollection" and ports_fc["features"] == []
        assert rz_fc["type"] == "FeatureCollection" and rz_fc["features"] == []
        assert pz_fc["type"] == "FeatureCollection" and pz_fc["features"] == []

    failing_db = MagicMock()
    failing_db.query.side_effect = RuntimeError("PostGIS connection lost")

    with caplog.at_level(logging.ERROR):
        with pytest.raises(RuntimeError, match="PostGIS connection lost"):
            GeoSpatialService.get_ports(failing_db)
        with pytest.raises(RuntimeError, match="PostGIS connection lost"):
            GeoSpatialService.get_restricted_zones(failing_db)
        with pytest.raises(RuntimeError, match="PostGIS connection lost"):
            GeoSpatialService.get_protected_zones(failing_db)


def test_spatial_layers_orm_containing_zones_access():
    """Verify SQLAlchemy ORM RestrictedZone/ProtectedZone instances do not raise TypeError when checked for containment."""
    mock_db = MagicMock()
    orm_rz = RestrictedZone(id=42, name="Naval Range Alpha", zone_type="MILITARY_EXCLUSION", is_active=True)
    orm_rz_no_id = RestrictedZone(id=None, name="Transient Zone", zone_type="MILITARY_EXCLUSION", is_active=True)
    orm_pz = ProtectedZone(id=77, name="Coringa MPA", zone_type="MARINE_PROTECTED_AREA", is_active=True)

    rz_dict_match = {
        "id": 42,
        "name": "Naval Range Alpha",
        "zone_type": "MILITARY_EXCLUSION",
        "description": "Test zone",
        "authority": "Indian Navy",
        "is_active": True,
        "distance_km": 0.0,
        "geometry_geojson": {"type": "Polygon", "coordinates": [[[83.0, 17.0], [83.2, 17.0], [83.2, 17.2], [83.0, 17.2], [83.0, 17.0]]]},
        "created_at": datetime.now(timezone.utc),
    }
    rz_dict_other = {**rz_dict_match, "id": 99, "name": "Other Range", "distance_km": 12.5}
    pz_dict_match = {**rz_dict_match, "id": 77, "name": "Coringa MPA", "zone_type": "MARINE_PROTECTED_AREA"}

    with (
        patch.object(SpatialLayersService, "ensure_reference_spatial_data", return_value=True),
        patch.object(GeoSpatialService, "get_containing_restricted_zones", return_value=[orm_rz, orm_rz_no_id]),
        patch.object(GeoSpatialService, "get_nearby_restricted_zones", return_value=[rz_dict_match, rz_dict_other]),
        patch.object(GeoSpatialService, "get_containing_protected_zones", return_value=[orm_pz]),
        patch.object(GeoSpatialService, "get_nearby_protected_zones", return_value=[pz_dict_match]),
    ):
        rz_fc = SpatialLayersService.get_restricted_zones_geojson(mock_db, latitude=17.1, longitude=83.1)
        assert len(rz_fc["features"]) == 2
        by_id = {f["properties"]["id"]: f["properties"]["contains_selected_location"] for f in rz_fc["features"]}
        assert by_id[42] is True
        assert by_id[99] is False

        pz_fc = SpatialLayersService.get_protected_zones_geojson(mock_db, latitude=17.1, longitude=83.1)
        assert len(pz_fc["features"]) == 1
        assert pz_fc["features"][0]["properties"]["contains_selected_location"] is True


def test_spatial_layers_telemetry_fallback_logging_and_db_get(caplog):
    """Verify stale telemetry refresh uses imported MarineDataService, logs cleanly without NameError, and uses db.get()."""
    mock_db = MagicMock()
    query_mock = mock_db.query.return_value
    query_mock.filter.return_value = query_mock
    query_mock.order_by.return_value = query_mock
    query_mock.first.return_value = None

    eo_row = EarthObservation(
        id=321,
        source="Copernicus Marine / Sentinel-3 EO",
        satellite_platform="Sentinel-3",
        sensor_instrument="OLCI",
        latitude=17.6868,
        longitude=83.2185,
        chlorophyll_a_mg_m3=1.35,
        ocean_colour="Blue-Green",
        sea_surface_temperature_c=28.4,
        observed_at=datetime.now(timezone.utc),
    )
    mock_db.get.return_value = eo_row

    now_utc = datetime.now(timezone.utc)
    with (
        patch("services.spatial_layers.FishingDataCollector.get_weather_evidence", return_value={}),
        patch("services.spatial_layers.FishingDataCollector.get_marine_evidence", return_value={}),
        patch("services.spatial_layers.FishingDataCollector.get_earth_observation_evidence", return_value={}),
        patch("services.spatial_layers.MarineDataService.fetch_marine_intelligence", side_effect=RuntimeError("provider timeout")),
        patch("ingestion.earth_observation.EarthObservationIngestionService.ingest", return_value={"observation_id": 321, "measurements": {"chlorophyll_a_mg_m3": 1.35}}),
        caplog.at_level(logging.WARNING),
    ):
        weather_d, marine_d, eo_d = SpatialLayersService._resolve_coastal_telemetry(
            db=mock_db,
            latitude=17.6868,
            longitude=83.2185,
            now_utc=now_utc,
        )

    assert isinstance(weather_d, dict)
    assert isinstance(marine_d, dict)
    assert eo_d["chlorophyll_a_mg_m3"] == 1.35
    mock_db.get.assert_called_once_with(EarthObservation, 321)
    assert any("MarineDataService telemetry resolution fallback error" in rec.message for rec in caplog.records)


def test_ensure_reference_spatial_data_logs_and_returns_false_on_error(caplog):
    """Verify ensure_reference_spatial_data logs failures, rolls back, and returns False instead of silently succeeding."""
    failing_db = MagicMock()
    failing_db.query.side_effect = RuntimeError("table missing")

    with caplog.at_level(logging.WARNING):
        ok = SpatialLayersService.ensure_reference_spatial_data(failing_db)

    assert ok is False
    failing_db.rollback.assert_called_once()
    assert any("Failed to ensure reference spatial data" in rec.message for rec in caplog.records)



# ---------------------------------------------------------------------------
# P0-C2 Evidence-Based Marine Risk Engine Tests
# ---------------------------------------------------------------------------

def test_p0c2_route_sampling_and_risk_dimensions():
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from services.freshness import FreshnessCategory
    from services.marine_operations import MarineOperationsService

    # Short route -> origin, midpoint, destination
    short_pts = MarineOperationsService._sample_route_points(16.9, 82.2, 17.2, 82.4, 40.0)
    assert [p[0] for p in short_pts] == ["origin", "midpoint", "destination"]

    # Long route (> 100 km) -> includes intermediate segments
    long_pts = MarineOperationsService._sample_route_points(13.0, 80.2, 17.7, 83.3, 600.0)
    assert len(long_pts) > 3
    assert long_pts[0][0] == "origin"
    assert long_pts[-1][0] == "destination"

    now = datetime.now(timezone.utc)
    clear_nav = {
        "restricted_zone_intersection": False,
        "origin_in_restricted_zone": False,
        "destination_in_restricted_zone": False,
        "protected_zone_intersection": False,
        "origin_in_protected_zone": False,
        "destination_in_protected_zone": False,
    }

    # 1. All telemetry unavailable -> INSUFFICIENT + UNKNOWN
    dims_empty, conflicts_empty, r_lvl, e_stat = MarineOperationsService._build_risk_dimensions(
        marine_candidates=[],
        weather_candidates=[],
        is_blocked=False,
        is_warning=False,
        is_caution=False,
        nav_res=clear_nav,
        cyclones=[],
        active_alerts=[],
        intersecting_hazards=[],
    )
    assert r_lvl == "UNKNOWN"
    assert e_stat == "INSUFFICIENT"
    assert dims_empty["wave_swell"]["status"] == "UNAVAILABLE"
    assert dims_empty["wind"]["status"] == "UNAVAILABLE"
    assert conflicts_empty == []

    # 2. Conflicting wave providers + high wind -> CONFLICTED + WARNING + SUFFICIENT
    m1 = SimpleNamespace(wave_height_m=1.2, ocean_current_velocity_kmh=1.5, sea_surface_temperature_c=28.5, source="INCOIS", observed_at=now)
    m2 = SimpleNamespace(wave_height_m=3.8, ocean_current_velocity_kmh=None, sea_surface_temperature_c=None, source="Copernicus", observed_at=now)
    w1 = SimpleNamespace(wind_speed_kmh=60.0, source="Open-Meteo", observed_at=now)
    dims_conf, conflicts, r_lvl2, e_stat2 = MarineOperationsService._build_risk_dimensions(
        marine_candidates=[("origin", m1, FreshnessCategory.FRESH), ("midpoint", m2, FreshnessCategory.FRESH)],
        weather_candidates=[("origin", w1, FreshnessCategory.FRESH)],
        is_blocked=False,
        is_warning=True,
        is_caution=False,
        nav_res=clear_nav,
        cyclones=[],
        active_alerts=[],
        intersecting_hazards=[],
    )
    assert dims_conf["wave_swell"]["status"] == "CONFLICTED"
    assert len(conflicts) == 1
    assert dims_conf["wind"]["level"] == "WARNING"
    assert dims_conf["ocean_current"]["status"] == "NOT_APPLICABLE"
    assert r_lvl2 == "WARNING"
    assert e_stat2 == "SUFFICIENT"

    # 3. CRITICAL restricted zone + missing telemetry -> CRITICAL preserved, INSUFFICIENT evidence
    blocked_nav = dict(clear_nav, restricted_zone_intersection=True)
    dims_crit, _, r_lvl3, e_stat3 = MarineOperationsService._build_risk_dimensions(
        marine_candidates=[],
        weather_candidates=[],
        is_blocked=True,
        is_warning=False,
        is_caution=False,
        nav_res=blocked_nav,
        cyclones=[],
        active_alerts=[],
        intersecting_hazards=[],
    )
    assert dims_crit["spatial_zones"]["level"] == "CRITICAL"
    assert r_lvl3 == "CRITICAL"
    assert e_stat3 == "INSUFFICIENT"



def test_p0c21_visibility_stale_current_sst_and_conflict_window():
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace
    from services.freshness import FreshnessCategory
    from services.marine_operations import MarineOperationsService

    now = datetime.now(timezone.utc)
    clear_nav = {
        "restricted_zone_intersection": False,
        "origin_in_restricted_zone": False,
        "destination_in_restricted_zone": False,
        "protected_zone_intersection": False,
        "origin_in_protected_zone": False,
        "destination_in_protected_zone": False,
    }

    # Stale current & SST -> STALE status; visibility -> UNAVAILABLE; >6h apart -> not conflicted
    m_new = SimpleNamespace(wave_height_m=1.2, ocean_current_velocity_kmh=2.0, sea_surface_temperature_c=28.0, source="INCOIS", observed_at=now)
    m_old_diff = SimpleNamespace(wave_height_m=3.6, ocean_current_velocity_kmh=None, sea_surface_temperature_c=None, source="Copernicus", observed_at=now - timedelta(hours=8))
    dims, conflicts, _, _ = MarineOperationsService._build_risk_dimensions(
        marine_candidates=[
            ("origin", m_new, FreshnessCategory.FRESH),
            ("midpoint", m_old_diff, FreshnessCategory.FRESH),
        ],
        weather_candidates=[],
        is_blocked=False,
        is_warning=False,
        is_caution=False,
        nav_res=clear_nav,
        cyclones=[],
        active_alerts=[],
        intersecting_hazards=[],
    )
    assert dims["visibility"]["status"] == "UNAVAILABLE"
    assert dims["wave_swell"]["status"] == "ASSESSED"
    assert conflicts == []

    m_stale = SimpleNamespace(wave_height_m=None, ocean_current_velocity_kmh=1.5, sea_surface_temperature_c=27.5, source="INCOIS", observed_at=now - timedelta(hours=48))
    dims_stale, _, _, _ = MarineOperationsService._build_risk_dimensions(
        marine_candidates=[("origin", m_stale, FreshnessCategory.STALE)],
        weather_candidates=[],
        is_blocked=False,
        is_warning=False,
        is_caution=False,
        nav_res=clear_nav,
        cyclones=[],
        active_alerts=[],
        intersecting_hazards=[],
    )
    assert dims_stale["ocean_current"]["status"] == "STALE"
    assert dims_stale["sea_surface_temperature"]["status"] == "STALE"
