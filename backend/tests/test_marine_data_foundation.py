from datetime import datetime, timezone, timedelta
from typing import Any, Dict
import numpy as np
import pytest
import requests
from unittest.mock import MagicMock, patch


from fastapi.testclient import TestClient

from connectors.base import BaseMarineDataProvider
from connectors.copernicus import CopernicusProvider
from connectors.fallback import FallbackMarineProvider, _safe_float
from connectors.imd import IMDProvider
from connectors.incois import INCOISProvider
from database import SessionLocal
from main import app
from models.marine import MarineObservation
from schemas.marine import DynamicMarineConditionsResponse
from schemas.marine_provider import (
    DataFreshnessStatus,
    DataQualityStatus,
    MarineDataType,
    MultiSourceMarineResponse,
    NormalizedMarineRecord,
    ProviderHealthResponse,
    ProviderResponse,
    ProviderStatus,
)
from services.freshness import (
    FreshnessCategory,
    evaluate_freshness,
    evaluate_parameter_freshness,
)
from services.marine_data import MarineDataService
from services.validation import DataValidator, PHYSICAL_BOUNDS


# ==============================================================================
# TEST 1: Provider Interface Compliance
# ==============================================================================
def test_provider_interface_compliance():
    providers = [
        INCOISProvider(),
        IMDProvider(),
        CopernicusProvider(),
        FallbackMarineProvider(),
    ]

    for p in providers:
        assert isinstance(p, BaseMarineDataProvider)
        assert isinstance(p.provider_name, str) and len(p.provider_name) > 0
        assert isinstance(p.provider_category, str)
        assert isinstance(p.governing_authority, str)
        assert isinstance(p.is_configured, bool)

        health: ProviderHealthResponse = p.check_health()
        assert health.name == p.provider_name
        assert health.status in ProviderStatus


# ==============================================================================
# TEST 2: Normalized Marine Data Structure & Metadata
# ==============================================================================
def test_normalized_marine_data_structure():
    now_iso = datetime.now(timezone.utc).isoformat()
    record = NormalizedMarineRecord(
        parameter="wave_height",
        value=1.85,
        unit="m",
        latitude=16.9891,
        longitude=82.2475,
        valid_time=now_iso,
        retrieved_at=now_iso,
        source="INCOIS",
        data_type=MarineDataType.OBSERVED,
        freshness_status=DataFreshnessStatus.FRESH,
        quality_status=DataQualityStatus.VALIDATED,
        confidence=0.95,
        raw_identifier="BUOY_BD09",
    )

    assert record.parameter == "wave_height"
    assert record.value == 1.85
    assert record.unit == "m"
    assert record.source == "INCOIS"
    assert record.data_type == MarineDataType.OBSERVED
    assert record.quality_status == DataQualityStatus.VALIDATED
    assert record.confidence == 0.95


# ==============================================================================
# TEST 3: Coordinate Validation
# ==============================================================================
def test_coordinate_validation():
    # Valid coordinates
    valid, err = DataValidator.validate_coordinates(16.9891, 82.2475)
    assert valid is True
    assert err is None

    # Invalid latitude
    valid, err = DataValidator.validate_coordinates(95.0, 82.2475)
    assert valid is False
    assert "Latitude" in err

    # Invalid longitude
    valid, err = DataValidator.validate_coordinates(16.9891, -195.0)
    assert valid is False
    assert "Longitude" in err

    # Non-numeric
    valid, err = DataValidator.validate_coordinates("invalid", 82.2475)  # type: ignore
    assert valid is False


# ==============================================================================
# TEST 4: Physical Numerical Range Validation
# ==============================================================================
def test_numerical_range_validation():
    # Valid wave height
    valid, err = DataValidator.validate_numerical_range("wave_height", 2.4, "m")
    assert valid is True
    assert err is None

    # Impossible wave height (e.g. 50m)
    valid, err = DataValidator.validate_numerical_range("wave_height", 50.0, "m")
    assert valid is False
    assert "Physical range violation" in err

    # Impossible SST (e.g. 60°C)
    valid, err = DataValidator.validate_numerical_range("sea_surface_temperature", 60.0, "C")
    assert valid is False

    # Impossible wind speed (e.g. 500 km/h)
    valid, err = DataValidator.validate_numerical_range("wind_speed", 500.0, "km/h")
    assert valid is False

    # NaN / Inf detection
    valid, err = DataValidator.validate_numerical_range("wave_height", float("nan"), "m")
    assert valid is False


# ==============================================================================
# TEST 5: Timestamp Validation
# ==============================================================================
def test_timestamp_validation():
    now_iso = datetime.now(timezone.utc).isoformat()
    valid, dt, err = DataValidator.validate_timestamp(now_iso)
    assert valid is True
    assert dt is not None
    assert err is None

    # Invalid timestamp string
    valid, dt, err = DataValidator.validate_timestamp("not-a-timestamp")
    assert valid is False
    assert "Invalid ISO 8601" in err

    # Ancient timestamp (> 30 days old)
    ancient = (datetime.now(timezone.utc) - timedelta(days=45)).isoformat()
    valid, dt, err = DataValidator.validate_timestamp(ancient)
    assert valid is False
    assert "older than" in err


# ==============================================================================
# TEST 6: Parameter-Specific Freshness Calculation
# ==============================================================================
def test_parameter_specific_freshness():
    now = datetime.now(timezone.utc)

    # 1. High frequency wave buoy (age = 2 hours) -> AGING for buoy
    buoy_2h = now - timedelta(hours=2)
    buoy_freshness = evaluate_parameter_freshness(buoy_2h, parameter="wave_height", provider="INCOIS", current_time=now)
    assert buoy_freshness == DataFreshnessStatus.AGING

    # 2. Satellite EO product (age = 18 hours) -> FRESH for satellite pass
    sat_18h = now - timedelta(hours=18)
    sat_freshness = evaluate_parameter_freshness(sat_18h, parameter="chlorophyll_a", provider="Copernicus", current_time=now)
    assert sat_freshness == DataFreshnessStatus.FRESH

    # 3. Forecast model (age = 10 hours) -> STALE
    model_10h = now - timedelta(hours=10)
    model_freshness = evaluate_parameter_freshness(model_10h, parameter="wave_height", provider="Fallback", current_time=now)
    assert model_freshness == DataFreshnessStatus.STALE


# ==============================================================================
# TEST 7: Provider Failure Handling (No Fake Data)
# ==============================================================================
def test_provider_failure_handling():
    # 1. INCOIS Provider: Disabled/unconfigured provider returns CONFIGURATION_REQUIRED
    incois_disabled = INCOISProvider()
    incois_disabled.enabled = False
    assert incois_disabled.is_configured is False
    resp_incois = incois_disabled.fetch_marine_data(latitude=16.9891, longitude=82.2475)
    assert resp_incois.status == ProviderStatus.CONFIGURATION_REQUIRED
    assert len(resp_incois.records) == 0

    # 2. INCOIS Provider: Extraction/network exception returns UNAVAILABLE
    incois_enabled = INCOISProvider()
    incois_enabled.enabled = True
    with patch.object(incois_enabled, "_fetch_from_rsmc_netcdf", side_effect=requests.RequestException("INCOIS RSMC network connection failed")):
        err_resp_incois = incois_enabled.fetch_marine_data(latitude=16.9891, longitude=82.2475)
        assert err_resp_incois.status == ProviderStatus.UNAVAILABLE
        assert len(err_resp_incois.records) == 0

    # 3. IMD Provider: Unconfigured provider (missing key) returns CONFIGURATION_REQUIRED
    imd_unconfigured = IMDProvider(api_key="   ")
    resp_imd = imd_unconfigured.fetch_marine_data(latitude=16.9891, longitude=82.2475)
    assert resp_imd.status == ProviderStatus.CONFIGURATION_REQUIRED
    assert len(resp_imd.records) == 0

    # 4. IMD Provider: Upstream 502 error returns UNAVAILABLE
    imd_cfg = IMDProvider(api_key="mock_valid_token")
    imd_cfg.email = "test@example.com"
    imd_cfg.password = "test-password"
    with patch.object(imd_cfg, "_get_access_token", return_value="mock_valid_token"), \
         patch.object(imd_cfg._session, "get") as mock_get:
        mock_get.return_value.status_code = 502
        mock_get.return_value.text = "502 Bad Gateway"
        mock_get.return_value.raise_for_status.side_effect = requests.HTTPError("502 Bad Gateway")
        err_resp_imd = imd_cfg.fetch_marine_data(latitude=16.9891, longitude=82.2475)
        assert err_resp_imd.status == ProviderStatus.UNAVAILABLE
        assert len(err_resp_imd.records) == 0


# ==============================================================================
# TEST 8: Missing Data Handling
# ==============================================================================
def test_missing_data_handling():
    # 1. INCOIS Provider: Masked/land grid point or empty extraction returns NO_DATA
    incois_provider = INCOISProvider()
    with patch.object(incois_provider, "_fetch_from_rsmc_netcdf", return_value=([], {})):
        resp_incois = incois_provider.fetch_marine_data(latitude=16.9891, longitude=82.2475)
        assert resp_incois.status == ProviderStatus.NO_DATA
        assert len(resp_incois.records) == 0

    # 2. IMD Provider: 404 endpoint returns NO_DATA
    imd_cfg = IMDProvider(api_key="mock_valid_token")
    imd_cfg.email = "test@example.com"
    imd_cfg.password = "test-password"
    with patch.object(imd_cfg, "_get_access_token", return_value="mock_valid_token"), \
         patch.object(imd_cfg._session, "get") as mock_get:
        mock_get.return_value.status_code = 404
        mock_get.return_value.url = imd_cfg.BULLETIN_ENDPOINT
        mock_get.return_value.text = "Not Found"
        resp_imd = imd_cfg.fetch_marine_data(latitude=16.9891, longitude=82.2475)
        assert resp_imd.status == ProviderStatus.UNAVAILABLE
        assert len(resp_imd.records) == 0


# ==============================================================================
# TEST 9: Invalid Provider Response Handling
# ==============================================================================
def test_invalid_provider_response_handling():
    # 1. INCOIS Provider: RSMC extraction unexpected error returns UNAVAILABLE
    incois_provider = INCOISProvider()
    with patch.object(incois_provider, "_fetch_from_rsmc_netcdf", side_effect=RuntimeError("Corrupted NetCDF structure")):
        resp_incois = incois_provider.fetch_marine_data(latitude=16.9891, longitude=82.2475)
        assert resp_incois.status == ProviderStatus.UNAVAILABLE
        assert len(resp_incois.records) == 0

    # 2. IMD Provider: Malformed JSON returns INVALID_RESPONSE
    imd_cfg = IMDProvider(api_key="mock_valid_token")
    imd_cfg.email = "test@example.com"
    imd_cfg.password = "test-password"
    with patch.object(imd_cfg, "_get_access_token", return_value="mock_valid_token"), \
         patch.object(imd_cfg._session, "get") as mock_get:
        mock_get.return_value.status_code = 200
        mock_get.return_value.raise_for_status = MagicMock()
        mock_get.return_value.json.side_effect = ValueError("Malformed JSON string")
        resp_imd = imd_cfg.fetch_marine_data(latitude=16.9891, longitude=82.2475)
        assert resp_imd.status == ProviderStatus.INVALID_RESPONSE
        assert len(resp_imd.records) == 0


# ==============================================================================
# TEST 10: Database Persistence with Validation
# ==============================================================================
def test_database_persistence_with_validation():
    db = SessionLocal()
    try:
        service = MarineDataService()
        now = datetime.now(timezone.utc)
        now_iso = now.isoformat()

        records = [
            NormalizedMarineRecord(
                parameter="wave_height",
                value=1.45,
                unit="m",
                latitude=17.6868,
                longitude=83.2185,
                valid_time=now_iso,
                retrieved_at=now_iso,
                source="Fallback (Open-Meteo / GFS)",
                data_type=MarineDataType.MODEL,
                freshness_status=DataFreshnessStatus.FRESH,
                quality_status=DataQualityStatus.VALIDATED,
            ),
            NormalizedMarineRecord(
                parameter="sea_surface_temperature",
                value=28.2,
                unit="C",
                latitude=17.6868,
                longitude=83.2185,
                valid_time=now_iso,
                retrieved_at=now_iso,
                source="Fallback (Open-Meteo / GFS)",
                data_type=MarineDataType.MODEL,
                freshness_status=DataFreshnessStatus.FRESH,
                quality_status=DataQualityStatus.VALIDATED,
            ),
        ]

        service._persist_records(db, 17.6868, 83.2185, records, now)

        # Query back from DB
        obs = (
            db.query(MarineObservation)
            .filter(
                MarineObservation.latitude == 17.6868,
                MarineObservation.longitude == 83.2185,
                MarineObservation.source == "Fallback (Open-Meteo / GFS)",
            )
            .order_by(MarineObservation.id.desc())
            .first()
        )
        assert obs is not None
        assert obs.wave_height_m == 1.45
        assert obs.sea_surface_temperature_c == 28.2
    finally:
        db.close()


# ==============================================================================
# TEST 11: Marine Intelligence API Multi-Source Response
# ==============================================================================
def test_marine_intelligence_service_multi_source():
    # Mock fallback provider
    mock_fallback = MagicMock(spec=FallbackMarineProvider)
    now_iso = datetime.now(timezone.utc).isoformat()
    mock_fallback.provider_name = "Fallback (Open-Meteo / GFS)"
    mock_fallback.fetch_marine_data.return_value = ProviderResponse(
        provider_name="Fallback (Open-Meteo / GFS)",
        status=ProviderStatus.HEALTHY,
        records=[
            NormalizedMarineRecord(
                parameter="wave_height",
                value=1.6,
                unit="m",
                latitude=17.6868,
                longitude=83.2185,
                valid_time=now_iso,
                retrieved_at=now_iso,
                source="Fallback (Open-Meteo / GFS)",
                data_type=MarineDataType.MODEL,
                freshness_status=DataFreshnessStatus.FRESH,
                quality_status=DataQualityStatus.VALIDATED,
            )
        ],
    )

    service = MarineDataService(providers={"Fallback": mock_fallback})
    res = service.fetch_marine_intelligence(
        latitude=17.6868,
        longitude=83.2185,
        location_name="Visakhapatnam Coast",
        save_to_db=False,
    )

    assert res.is_coastal is True
    assert res.latitude == 17.6868
    assert res.longitude == 83.2185
    assert len(res.records) >= 1
    assert res.records[0].parameter == "wave_height"
    assert res.records[0].value == 1.6
    assert res.records[0].source == "Fallback (Open-Meteo / GFS)"


# ==============================================================================
# TEST 12: Regional bulletins remain separate from point observations
# ============================================================================
def test_regional_bulletins_are_not_validated_or_persisted():
    mock_imd = MagicMock()
    mock_imd.provider_name = "IMD"
    mock_imd.fetch_marine_data.return_value = ProviderResponse(
        provider_name="IMD",
        status=ProviderStatus.HEALTHY,
        records=[],
        regional_bulletins=[
            {
                "region": "North Bay",
                "region_id": "NB-1",
                "wind_direction": "Northeasterly",
                "wind_speed_min_knots": 15,
                "wind_speed_max_knots": 20,
                "gust_speed_knots": 25,
                "original_wind_text": "Mainly Northeasterly, 15 - 20 kts gusting 25 kts",
                "source": "IMD",
                "retrieved_at": datetime.now(timezone.utc).isoformat(),
                "raw_data": {"Region": "North Bay", "Wind": "Mainly Northeasterly, 15 - 20 kts gusting 25 kts"},
            }
        ],
    )

    service = MarineDataService(providers={"IMD": mock_imd})
    service._persist_records = MagicMock()

    res = service.fetch_marine_intelligence(
        latitude=17.6868,
        longitude=83.2185,
        location_name="Visakhapatnam Coast",
        db=MagicMock(),
        save_to_db=True,
        use_cache=False,
    )

    assert res.records == []
    assert len(res.regional_bulletins) == 1
    assert res.regional_bulletins[0].region == "North Bay"
    service._persist_records.assert_not_called()


# ============================================================================
# TEST 13: Source Provenance Preservation
# ==============================================================================
def test_source_provenance_preservation():
    now_iso = datetime.now(timezone.utc).isoformat()
    
    incois_rec = NormalizedMarineRecord(
        parameter="wave_height",
        value=1.8,
        unit="m",
        latitude=16.9891,
        longitude=82.2475,
        valid_time=now_iso,
        retrieved_at=now_iso,
        source="INCOIS",
        data_type=MarineDataType.OBSERVED,
        freshness_status=DataFreshnessStatus.FRESH,
        quality_status=DataQualityStatus.VALIDATED,
    )

    fallback_rec = NormalizedMarineRecord(
        parameter="wave_height",
        value=1.5,
        unit="m",
        latitude=16.9891,
        longitude=82.2475,
        valid_time=now_iso,
        retrieved_at=now_iso,
        source="Fallback (Open-Meteo / GFS)",
        data_type=MarineDataType.MODEL,
        freshness_status=DataFreshnessStatus.FRESH,
        quality_status=DataQualityStatus.VALIDATED,
    )

    # Provenance retains individual source attribution and data types
    assert incois_rec.source == "INCOIS"
    assert incois_rec.data_type == MarineDataType.OBSERVED
    assert incois_rec.value == 1.8

    assert fallback_rec.source == "Fallback (Open-Meteo / GFS)"
    assert fallback_rec.data_type == MarineDataType.MODEL
    assert fallback_rec.value == 1.5


# ==============================================================================
# TEST 13: Demo / Seed Data Isolation (Inland Blocking)
# ==============================================================================
def test_demo_data_isolation_inland():
    service = MarineDataService()
    # New Delhi (Inland)
    res = service.fetch_marine_intelligence(
        latitude=28.6139,
        longitude=77.2090,
        location_name="New Delhi",
        save_to_db=False,
    )

    # Must be blocked: no fake wave numbers
    assert res.is_coastal is False
    assert len(res.records) == 0
    assert len(res.warnings) > 0
    assert "Inland location detected" in res.warnings[0]


# ==============================================================================
# TEST 14: Agent Consumption of Normalized Data
# ==============================================================================
def test_agent_consumption_of_normalized_data():
    from agents.marine_conditions.agent import MarineConditionsIntelligenceAgent
    from agents.marine_conditions.schemas import MarineConditionsQuery

    db = SessionLocal()
    try:
        agent = MarineConditionsIntelligenceAgent()
        query = MarineConditionsQuery(latitude=17.6868, longitude=83.2185)
        assessment = agent.assess(db=db, query=query)

        assert assessment.agent == "marine_conditions"
        assert assessment.location["latitude"] == 17.6868
        assert assessment.sea_state is not None
        assert assessment.risk_level in ("LOW", "MODERATE", "HIGH", "CRITICAL")
    finally:
        db.close()


# ==============================================================================
# TEST 15: Fallback Env Configuration, URL Overrides & Disabled Mode
# ==============================================================================
def test_fallback_env_configuration_and_disabled_mode(monkeypatch):
    for truthy in ("true", "1", "yes", " YES "):
        monkeypatch.setenv("FALLBACK_ENABLED", truthy)
        p = FallbackMarineProvider()
        assert p.enabled is True
        assert p.is_configured is True

    for falsy in ("false", "0", "no", " NO "):
        monkeypatch.setenv("FALLBACK_ENABLED", falsy)
        p = FallbackMarineProvider()
        assert p.enabled is False
        assert p.is_configured is False

    # Disabled provider makes zero HTTP calls and returns CONFIGURATION_REQUIRED
    monkeypatch.setenv("FALLBACK_ENABLED", "false")
    disabled_provider = FallbackMarineProvider()
    with patch.object(disabled_provider._session, "get") as mock_get:
        res = disabled_provider.fetch_marine_data(latitude=17.6250, longitude=83.3250)
    assert res.status == ProviderStatus.CONFIGURATION_REQUIRED
    assert res.records == []
    mock_get.assert_not_called()

    # URL overrides via env and constructor, preserving defaults when blank
    monkeypatch.setenv("FALLBACK_ENABLED", "true")
    monkeypatch.setenv("FALLBACK_MARINE_API_URL", "  https://custom-marine.example/v1/marine  ")
    monkeypatch.setenv("FALLBACK_WEATHER_API_URL", "  https://custom-weather.example/v1/forecast  ")
    env_provider = FallbackMarineProvider()
    assert env_provider.marine_url == "https://custom-marine.example/v1/marine"
    assert env_provider.weather_url == "https://custom-weather.example/v1/forecast"

    ctor_provider = FallbackMarineProvider(
        enabled=False,
        marine_url="https://override-marine.example/v1",
        weather_url="https://override-weather.example/v1",
    )
    assert ctor_provider.enabled is False
    assert ctor_provider.marine_url == "https://override-marine.example/v1"
    assert ctor_provider.weather_url == "https://override-weather.example/v1"

    monkeypatch.setenv("FALLBACK_MARINE_API_URL", "   ")
    monkeypatch.setenv("FALLBACK_WEATHER_API_URL", "")
    default_provider = FallbackMarineProvider()
    assert default_provider.marine_url == FallbackMarineProvider.MARINE_URL
    assert default_provider.weather_url == FallbackMarineProvider.WEATHER_URL


# ==============================================================================
# TEST 16: Fallback Live Open-Meteo Retrieval, Provenance, UTC & Validation
# ==============================================================================
def test_fallback_live_open_meteo_retrieval():
    provider = FallbackMarineProvider(enabled=True)
    res = provider.fetch_marine_data(latitude=17.6250, longitude=83.3250)

    assert res.status == ProviderStatus.HEALTHY, f"Expected HEALTHY, got {res.status}: {res.error_message}"
    assert len(res.records) >= 12

    params = {r.parameter for r in res.records}
    # Both marine and atmospheric parameter groups present
    assert {"wave_height", "wave_direction", "wave_period", "sea_surface_temperature"}.issubset(params)
    assert {"wind_speed", "temperature", "relative_humidity", "pressure"}.issubset(params)

    for r in res.records:
        assert r.source == "Fallback (Open-Meteo / GFS)"
        assert r.data_type == MarineDataType.MODEL
        assert r.raw_identifier in ("OPEN_METEO_MARINE_V1", "OPEN_METEO_FORECAST_V1")
        assert r.valid_time.endswith("+00:00"), f"Expected UTC +00:00 timestamp, got {r.valid_time}"
        parsed = datetime.fromisoformat(r.valid_time)
        assert parsed.tzinfo is not None and parsed.utcoffset() == timezone.utc.utcoffset(None)

    valid_recs, rejected_recs = DataValidator.filter_and_validate_records(res.records)
    assert len(rejected_recs) == 0, f"Rejected fallback records: {rejected_recs}"
    assert len(valid_recs) == len(res.records)


# ==============================================================================
# TEST 17: Fallback Partial Endpoint Failure Isolation & Retry Recovery
# ==============================================================================
def test_fallback_partial_endpoint_failure_isolation():
    provider = FallbackMarineProvider(enabled=True, max_retries=1)

    marine_ok = MagicMock(status_code=200)
    marine_ok.json.return_value = {
        "current": {"time": "2026-12-10T12:00", "wave_height": 1.15, "sea_surface_temperature": 27.4}
    }
    weather_ok = MagicMock(status_code=200)
    weather_ok.json.return_value = {
        "current": {"time": "2026-12-10T12:15", "temperature_2m": 26.2, "wind_speed_10m": 14.0}
    }
    err_502 = MagicMock(status_code=502)

    # 1. Marine fails (502 after retry), Weather succeeds -> HEALTHY with weather records
    with patch.object(provider._session, "get", side_effect=[err_502, err_502, weather_ok]) as mock_get:
        res_w = provider.fetch_marine_data(latitude=17.6250, longitude=83.3250)
    assert res_w.status == ProviderStatus.HEALTHY
    assert {r.parameter for r in res_w.records} == {"temperature", "wind_speed"}
    assert mock_get.call_count == 3

    # 2. Marine succeeds, Weather times out (after retry) -> HEALTHY with marine records
    with patch.object(
        provider._session,
        "get",
        side_effect=[marine_ok, requests.Timeout("read timeout"), requests.Timeout("read timeout")],
    ) as mock_get:
        res_m = provider.fetch_marine_data(latitude=17.6250, longitude=83.3250)
    assert res_m.status == ProviderStatus.HEALTHY
    assert {r.parameter for r in res_m.records} == {"wave_height", "sea_surface_temperature"}
    assert mock_get.call_count == 3

    # 3. Transient ConnectionError / 503 recovers on single retry
    err_503 = MagicMock(status_code=503)
    with patch.object(
        provider._session,
        "get",
        side_effect=[requests.ConnectionError("reset"), marine_ok, err_503, weather_ok],
    ) as mock_get:
        res_retry = provider.fetch_marine_data(latitude=17.6250, longitude=83.3250)
    assert res_retry.status == ProviderStatus.HEALTHY
    assert len(res_retry.records) == 4
    assert mock_get.call_count == 4


# ==============================================================================
# TEST 18: Fallback Total Failure Classifications & Invalid Coordinates
# ==============================================================================
def test_fallback_total_failure_classifications():
    provider = FallbackMarineProvider(enabled=True, max_retries=1)

    # 1. Invalid coordinates -> INVALID_REQUEST without HTTP calls
    with patch.object(provider._session, "get") as mock_get:
        bad_lat = provider.fetch_marine_data(latitude=95.0, longitude=83.0)
        bad_lon = provider.fetch_marine_data(latitude=17.0, longitude=-185.0)
        bad_nan = provider.fetch_marine_data(latitude=float("nan"), longitude=83.0)
    assert bad_lat.status == ProviderStatus.INVALID_REQUEST
    assert bad_lon.status == ProviderStatus.INVALID_REQUEST
    assert bad_nan.status == ProviderStatus.INVALID_REQUEST
    mock_get.assert_not_called()

    # 2. Both endpoints return 502/503 -> UNAVAILABLE
    err_502 = MagicMock(status_code=502)
    err_503 = MagicMock(status_code=503)
    with patch.object(provider._session, "get", side_effect=[err_502, err_502, err_503, err_503]):
        res_5xx = provider.fetch_marine_data(latitude=17.6250, longitude=83.3250)
    assert res_5xx.status == ProviderStatus.UNAVAILABLE
    assert res_5xx.records == []

    # 3. Both endpoints time out -> TIMEOUT
    with patch.object(provider._session, "get", side_effect=requests.Timeout("timeout")):
        res_to = provider.fetch_marine_data(latitude=17.6250, longitude=83.3250)
    assert res_to.status == ProviderStatus.TIMEOUT
    assert res_to.records == []

    # 4. Malformed JSON -> INVALID_RESPONSE
    bad_json = MagicMock(status_code=200)
    bad_json.json.side_effect = ValueError("Malformed JSON")
    with patch.object(provider._session, "get", return_value=bad_json):
        res_bad = provider.fetch_marine_data(latitude=17.6250, longitude=83.3250)
    assert res_bad.status == ProviderStatus.INVALID_RESPONSE
    assert res_bad.records == []

    # 5. Both 404 or valid JSON with all-null values -> NO_DATA
    resp_404 = MagicMock(status_code=404)
    with patch.object(provider._session, "get", return_value=resp_404):
        res_404 = provider.fetch_marine_data(latitude=17.6250, longitude=83.3250)
    assert res_404.status == ProviderStatus.NO_DATA
    assert res_404.records == []

    null_json = MagicMock(status_code=200)
    null_json.json.return_value = {"current": {"time": "2026-12-10T12:00", "wave_height": None, "temperature_2m": None}}
    with patch.object(provider._session, "get", return_value=null_json):
        res_null = provider.fetch_marine_data(latitude=17.6250, longitude=83.3250)
    assert res_null.status == ProviderStatus.NO_DATA
    assert res_null.records == []


# ==============================================================================
# TEST 19: Fallback NaN/Inf/Masked Filtering & Independent Timestamps
# ==============================================================================
def test_fallback_nan_inf_masked_filtering_and_independent_timestamps():
    assert _safe_float(float("nan")) is None
    assert _safe_float(float("inf")) is None
    assert _safe_float(float("-inf")) is None
    assert _safe_float(np.ma.masked) is None
    assert _safe_float(True) is None
    assert _safe_float("not-a-number") is None
    assert _safe_float(12.5) == 12.5

    provider = FallbackMarineProvider(enabled=True)
    marine_payload = {
        "current": {
            "time": "2026-12-10T12:00",
            "wave_height": 1.4,
            "wave_direction": float("nan"),
            "wave_period": float("inf"),
            "swell_wave_height": np.ma.masked,
            "wind_wave_direction": 145.0,
            "wind_wave_period": 4.2,
        }
    }
    weather_payload = {
        "current": {
            "time": "2026-12-10T12:45",
            "temperature_2m": 27.5,
            "wind_speed_10m": float("-inf"),
            "relative_humidity_2m": "bad",
            "precipitation": True,
        }
    }

    records = provider._parse_fallback_payload(
        marine_payload,
        weather_payload,
        latitude=17.6250,
        longitude=83.3250,
        retrieved_at="2026-12-10T12:50:00+00:00",
    )
    by_param = {r.parameter: r for r in records}
    assert set(by_param.keys()) == {"wave_height", "wind_wave_direction", "wind_wave_period", "temperature"}
    assert by_param["wave_height"].valid_time == "2026-12-10T12:00:00+00:00"
    assert by_param["wind_wave_direction"].valid_time == "2026-12-10T12:00:00+00:00"
    assert by_param["wind_wave_period"].valid_time == "2026-12-10T12:00:00+00:00"
    assert by_param["temperature"].valid_time == "2026-12-10T12:45:00+00:00"


# ==============================================================================
# TEST 20: Fallback Wind-Wave Persistence, Duplicate Protection & primary_source=None
# ==============================================================================
def test_fallback_wind_wave_persistence_duplicate_protection_and_primary_source_none():
    # 1. primary_source remains None when all providers fail / return no records
    disabled_fallback = FallbackMarineProvider(enabled=False)
    empty_service = MarineDataService(providers={"Fallback": disabled_fallback})
    empty_res = empty_service.fetch_marine_intelligence(
        latitude=17.6250,
        longitude=83.3250,
        location_name="Visakhapatnam Offshore",
        save_to_db=False,
        use_cache=False,
    )
    assert empty_res.records == []
    assert empty_res.primary_source is None
    assert empty_res.provider_statuses["Fallback"] == ProviderStatus.CONFIGURATION_REQUIRED

    # 2. Wind-wave direction & period persistence + duplicate protection (non-destructive cleanup)
    db = SessionLocal()
    lat, lon = 19.1750, 84.9250
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()
    source_label = "Fallback (Open-Meteo / GFS)"

    existing_ids = {
        row_id
        for (row_id,) in db.query(MarineObservation.id)
        .filter(
            MarineObservation.latitude == lat,
            MarineObservation.longitude == lon,
            MarineObservation.source == source_label,
        )
        .all()
    }
    created_ids = []
    try:
        service = MarineDataService()
        records = [
            NormalizedMarineRecord(
                parameter="wave_height",
                value=1.25,
                unit="m",
                latitude=lat,
                longitude=lon,
                valid_time=now_iso,
                retrieved_at=now_iso,
                source=source_label,
                data_type=MarineDataType.MODEL,
                freshness_status=DataFreshnessStatus.FRESH,
                quality_status=DataQualityStatus.VALIDATED,
            ),
            NormalizedMarineRecord(
                parameter="wind_wave_height",
                value=0.35,
                unit="m",
                latitude=lat,
                longitude=lon,
                valid_time=now_iso,
                retrieved_at=now_iso,
                source=source_label,
                data_type=MarineDataType.MODEL,
                freshness_status=DataFreshnessStatus.FRESH,
                quality_status=DataQualityStatus.VALIDATED,
            ),
            NormalizedMarineRecord(
                parameter="wind_wave_direction",
                value=132.5,
                unit="deg",
                latitude=lat,
                longitude=lon,
                valid_time=now_iso,
                retrieved_at=now_iso,
                source=source_label,
                data_type=MarineDataType.MODEL,
                freshness_status=DataFreshnessStatus.FRESH,
                quality_status=DataQualityStatus.VALIDATED,
            ),
            NormalizedMarineRecord(
                parameter="wind_wave_period",
                value=3.8,
                unit="s",
                latitude=lat,
                longitude=lon,
                valid_time=now_iso,
                retrieved_at=now_iso,
                source=source_label,
                data_type=MarineDataType.MODEL,
                freshness_status=DataFreshnessStatus.FRESH,
                quality_status=DataQualityStatus.VALIDATED,
            ),
        ]

        service._persist_records(db, lat, lon, records, now)
        rows_1 = [
            r
            for r in db.query(MarineObservation)
            .filter(
                MarineObservation.latitude == lat,
                MarineObservation.longitude == lon,
                MarineObservation.source == source_label,
            )
            .all()
            if r.id not in existing_ids
        ]
        created_ids = [r.id for r in rows_1]
        assert len(rows_1) == 1
        assert rows_1[0].wind_wave_height_m == 0.35
        assert rows_1[0].wind_wave_direction_deg == 132.5
        assert rows_1[0].wind_wave_period_s == 3.8

        # Second persist within 30-min window must hit duplicate protection
        service._persist_records(db, lat, lon, records, now)
        rows_2 = [
            r
            for r in db.query(MarineObservation)
            .filter(
                MarineObservation.latitude == lat,
                MarineObservation.longitude == lon,
                MarineObservation.source == source_label,
            )
            .all()
            if r.id not in existing_ids
        ]
        created_ids = [r.id for r in rows_2]
        assert len(rows_2) == 1
    finally:
        if created_ids:
            db.query(MarineObservation).filter(MarineObservation.id.in_(created_ids)).delete(synchronize_session=False)
            db.commit()
        db.close()


# ==============================================================================
# TEST 21-30: GET /api/v1/marine/conditions-dynamic Data Integrity & Schema
# ==============================================================================
def _make_record(
    parameter: str,
    value: float,
    unit: str,
    source: str = "INCOIS",
    data_type: MarineDataType = MarineDataType.FORECAST,
    freshness: DataFreshnessStatus = DataFreshnessStatus.FRESH,
    lat: float = 17.6868,
    lon: float = 83.2185,
) -> NormalizedMarineRecord:
    now_iso = datetime.now(timezone.utc).isoformat()
    return NormalizedMarineRecord(
        parameter=parameter,
        value=value,
        unit=unit,
        latitude=lat,
        longitude=lon,
        valid_time=now_iso,
        retrieved_at=now_iso,
        source=source,
        data_type=data_type,
        freshness_status=freshness,
        quality_status=DataQualityStatus.VALIDATED,
    )


def _call_dynamic_conditions_with_intel(intel: MultiSourceMarineResponse):
    client = TestClient(app)
    with patch("api.v1.marine.MarineDataService.fetch_marine_intelligence", return_value=intel):
        resp = client.get(
            f"/api/v1/marine/conditions-dynamic?latitude={intel.latitude}&longitude={intel.longitude}&location_name=Visakhapatnam"
        )
    assert resp.status_code == 200
    return resp.json()


def test_dynamic_conditions_schema_defaults_not_observed_or_fresh():
    """DynamicMarineConditionsResponse must not default data_type to OBSERVED or freshness to FRESH."""
    model = DynamicMarineConditionsResponse(
        availability_status="UNAVAILABLE",
        is_coastal=True,
        location_name="Visakhapatnam",
        latitude=17.6868,
        longitude=83.2185,
    )
    dumped = model.model_dump()
    assert dumped["data_type"] is None
    assert dumped["freshness"] is None
    assert dumped["source"] is None
    assert dumped["wave_height_m"] is None
    assert dumped["visibility_km"] is None
    # Verify JSON serialization emits null for missing measurements
    json_str = model.model_dump_json()
    assert '"wave_height_m":null' in json_str
    assert '"data_type":null' in json_str
    assert '"freshness":null' in json_str


def test_dynamic_conditions_no_observations_available():
    """When no observations exist, all measurements and metadata remain null with no false OBSERVED/FRESH."""
    intel = MultiSourceMarineResponse(
        latitude=17.6868,
        longitude=83.2185,
        location_name="Visakhapatnam",
        is_coastal=True,
        primary_source=None,
        records=[],
        provider_statuses={"INCOIS": ProviderStatus.NO_DATA, "Fallback": ProviderStatus.NO_DATA},
    )
    data = _call_dynamic_conditions_with_intel(intel)
    assert data["availability_status"] == "UNAVAILABLE"
    assert data["source"] is None
    assert data["data_type"] is None
    assert data["freshness"] is None
    assert data["safety_status"] is None
    assert data["risk_level"] is None
    for field in (
        "sea_state",
        "wave_height_m",
        "wave_period_s",
        "wave_direction_deg",
        "swell_height_m",
        "wind_wave_height_m",
        "wind_speed_kmh",
        "wind_speed_kts",
        "wind_direction_deg",
        "wind_direction_cardinal",
        "sea_surface_temperature_c",
        "ocean_current_velocity_kmh",
        "ocean_current_speed_kts",
        "ocean_current_direction_deg",
        "visibility_km",
        "chlorophyll_a_mg_m3",
    ):
        assert data[field] is None, f"Expected {field} to be None, got {data[field]!r}"

    # Verify PROVIDER_DOWN distinction when all queried providers are unreachable/timed out
    intel_down = MultiSourceMarineResponse(
        latitude=17.6868,
        longitude=83.2185,
        location_name="Visakhapatnam",
        is_coastal=True,
        primary_source=None,
        records=[],
        provider_statuses={"INCOIS": ProviderStatus.UNAVAILABLE, "Fallback": ProviderStatus.TIMEOUT},
    )
    down_data = _call_dynamic_conditions_with_intel(intel_down)
    assert down_data["availability_status"] == "PROVIDER_DOWN"
    assert down_data["source"] is None
    assert down_data["data_type"] is None
    assert down_data["freshness"] is None


def test_dynamic_conditions_wave_only_no_fallback_fabrication():
    """Wave-only response populates wave height & sea state only; all other metrics remain null."""
    intel = MultiSourceMarineResponse(
        latitude=17.6868,
        longitude=83.2185,
        location_name="Visakhapatnam",
        is_coastal=True,
        primary_source="INCOIS",
        records=[_make_record("wave_height", 1.8, "m", source="INCOIS", data_type=MarineDataType.FORECAST)],
        provider_statuses={"INCOIS": ProviderStatus.HEALTHY},
    )
    data = _call_dynamic_conditions_with_intel(intel)
    assert data["availability_status"] == "AVAILABLE"
    assert data["wave_height_m"] == 1.8
    assert data["sea_state"] == "Moderate"
    assert data["risk_level"] == "MODERATE"
    assert data["safety_status"] == "CAUTION"
    assert data["source"] == "INCOIS"
    assert data["data_type"] == "FORECAST"
    assert data["freshness"] == "FRESH"
    # None of the previously hardcoded fallback values may appear
    for missing in (
        "wave_period_s",
        "wave_direction_deg",
        "swell_height_m",
        "wind_wave_height_m",
        "wind_speed_kmh",
        "wind_speed_kts",
        "wind_direction_deg",
        "wind_direction_cardinal",
        "sea_surface_temperature_c",
        "ocean_current_velocity_kmh",
        "ocean_current_speed_kts",
        "ocean_current_direction_deg",
        "visibility_km",
    ):
        assert data[missing] is None, f"Fabricated value detected for {missing}: {data[missing]!r}"


def test_dynamic_conditions_wind_only_preserved():
    """Wind-only observations must remain AVAILABLE and must not fabricate wave/SST/current/visibility."""
    intel = MultiSourceMarineResponse(
        latitude=17.6868,
        longitude=83.2185,
        location_name="Visakhapatnam",
        is_coastal=True,
        primary_source="Fallback (Open-Meteo / GFS)",
        records=[
            _make_record("wind_speed", 37.0, "km/h", source="Fallback (Open-Meteo / GFS)", data_type=MarineDataType.MODEL),
            _make_record("wind_direction", 90.0, "deg", source="Fallback (Open-Meteo / GFS)", data_type=MarineDataType.MODEL),
        ],
        provider_statuses={"Fallback": ProviderStatus.HEALTHY},
    )
    data = _call_dynamic_conditions_with_intel(intel)
    assert data["availability_status"] == "AVAILABLE"
    assert data["wind_speed_kmh"] == 37.0
    assert data["wind_speed_kts"] == round(37.0 * 0.539957, 1)
    assert data["wind_direction_deg"] == 90.0
    assert data["wind_direction_cardinal"] == "E"
    assert data["risk_level"] == "MODERATE"
    assert data["safety_status"] == "CAUTION"
    assert data["data_type"] == "MODEL"
    assert data["wave_height_m"] is None
    assert data["sea_state"] is None
    assert data["sea_surface_temperature_c"] is None
    assert data["ocean_current_velocity_kmh"] is None
    assert data["visibility_km"] is None


def test_dynamic_conditions_temperature_only_preserved():
    """Temperature-only observations must remain AVAILABLE with null wave/wind/current/visibility/risk."""
    intel = MultiSourceMarineResponse(
        latitude=17.6868,
        longitude=83.2185,
        location_name="Visakhapatnam",
        is_coastal=True,
        primary_source="Copernicus Marine",
        records=[
            _make_record("sea_surface_temperature", 29.4, "C", source="Copernicus Marine", data_type=MarineDataType.OBSERVED),
        ],
        provider_statuses={"Copernicus": ProviderStatus.HEALTHY},
    )
    data = _call_dynamic_conditions_with_intel(intel)
    assert data["availability_status"] == "AVAILABLE"
    assert data["sea_surface_temperature_c"] == 29.4
    assert data["data_type"] == "OBSERVED"
    assert data["wave_height_m"] is None
    assert data["sea_state"] is None
    assert data["wind_speed_kmh"] is None
    assert data["ocean_current_velocity_kmh"] is None
    assert data["visibility_km"] is None
    assert data["risk_level"] is None
    assert data["safety_status"] is None


def test_dynamic_conditions_current_only_preserved():
    """Current-only observations must remain AVAILABLE and convert velocity to knots without fabricating other metrics."""
    intel = MultiSourceMarineResponse(
        latitude=17.6868,
        longitude=83.2185,
        location_name="Visakhapatnam",
        is_coastal=True,
        primary_source="INCOIS",
        records=[
            _make_record("ocean_current_velocity", 2.0, "km/h", source="INCOIS", data_type=MarineDataType.MODEL),
            _make_record("ocean_current_direction", 135.0, "deg", source="INCOIS", data_type=MarineDataType.MODEL),
        ],
        provider_statuses={"INCOIS": ProviderStatus.HEALTHY},
    )
    data = _call_dynamic_conditions_with_intel(intel)
    assert data["availability_status"] == "AVAILABLE"
    assert data["ocean_current_velocity_kmh"] == 2.0
    assert data["ocean_current_speed_kts"] == round(2.0 * 0.539957, 2)
    assert data["ocean_current_direction_deg"] == 135.0
    assert data["wave_height_m"] is None
    assert data["wind_speed_kmh"] is None
    assert data["sea_surface_temperature_c"] is None
    assert data["visibility_km"] is None


def test_dynamic_conditions_mixed_sources_and_stale_freshness():
    """Mixed-source observations preserve all sources, mark data_type=MIXED, and never mask STALE as FRESH."""
    intel = MultiSourceMarineResponse(
        latitude=17.6868,
        longitude=83.2185,
        location_name="Visakhapatnam",
        is_coastal=True,
        primary_source="INCOIS",
        records=[
            _make_record(
                "wave_height",
                1.1,
                "m",
                source="INCOIS",
                data_type=MarineDataType.FORECAST,
                freshness=DataFreshnessStatus.FRESH,
            ),
            _make_record(
                "sea_surface_temperature",
                27.8,
                "C",
                source="Copernicus Marine",
                data_type=MarineDataType.OBSERVED,
                freshness=DataFreshnessStatus.STALE,
            ),
            _make_record(
                "wind_speed",
                18.0,
                "km/h",
                source="Fallback (Open-Meteo / GFS)",
                data_type=MarineDataType.MODEL,
                freshness=DataFreshnessStatus.AGING,
            ),
        ],
        provider_statuses={"INCOIS": ProviderStatus.HEALTHY, "Copernicus": ProviderStatus.HEALTHY, "Fallback": ProviderStatus.HEALTHY},
    )
    data = _call_dynamic_conditions_with_intel(intel)
    assert data["availability_status"] == "AVAILABLE"
    assert "INCOIS" in data["source"]
    assert "Copernicus Marine" in data["source"]
    assert "Fallback (Open-Meteo / GFS)" in data["source"]
    assert data["data_type"] == "MIXED"
    assert data["freshness"] == "STALE"
    assert data["freshness"] != "FRESH"
    assert data["visibility_km"] is None


def test_dynamic_conditions_missing_source_provenance_remains_null():
    """When records and primary_source have no provenance, source must remain null rather than fabricating a label."""
    intel = MultiSourceMarineResponse(
        latitude=17.6868,
        longitude=83.2185,
        location_name="Visakhapatnam",
        is_coastal=True,
        primary_source=None,
        records=[
            _make_record(
                "visibility",
                8.5,
                "km",
                source="",
                data_type=MarineDataType.FORECAST,
                freshness=DataFreshnessStatus.AGING,
            ),
        ],
        provider_statuses={},
    )
    data = _call_dynamic_conditions_with_intel(intel)
    assert data["availability_status"] == "AVAILABLE"
    assert data["visibility_km"] == 8.5
    assert data["source"] is None
    assert data["data_type"] == "FORECAST"
    assert data["freshness"] == "AGING"
    assert data["wave_height_m"] is None
    assert data["wind_speed_kmh"] is None
    assert data["sea_surface_temperature_c"] is None


def test_provider_health_route_contract_and_zero_measurement_preservation():
    """Verify GET /api/v1/data-sources/providers/health contract and legitimate zero preservation."""
    client = TestClient(app)

    # Canonical provider health endpoint must return 200 and match ProviderHealthContract fields
    resp = client.get("/api/v1/data-sources/providers/health")
    assert resp.status_code == 200
    payload = resp.json()
    assert isinstance(payload, list)
    assert len(payload) >= 4
    expected_keys = {
        "name",
        "category",
        "authority",
        "enabled",
        "auth_configured",
        "status",
        "last_successful_retrieval",
        "last_failure",
        "details",
    }
    for item in payload:
        assert expected_keys.issubset(item.keys())

    # Old broken frontend path must not be silently registered
    wrong_resp = client.get("/api/v1/marine/providers/health")
    assert wrong_resp.status_code == 404

    # Legitimate 0.0 measurements must remain 0.0 (not treated as missing/null)
    intel_zero = MultiSourceMarineResponse(
        latitude=17.6868,
        longitude=83.2185,
        location_name="Visakhapatnam",
        is_coastal=True,
        primary_source="INCOIS",
        records=[
            _make_record("wave_height", 0.0, "m", source="INCOIS", data_type=MarineDataType.OBSERVED),
            _make_record("wind_speed", 0.0, "km/h", source="INCOIS", data_type=MarineDataType.OBSERVED),
            _make_record("ocean_current_velocity", 0.0, "km/h", source="INCOIS", data_type=MarineDataType.OBSERVED),
            _make_record("visibility", 0.0, "km", source="INCOIS", data_type=MarineDataType.OBSERVED),
        ],
        provider_statuses={"INCOIS": ProviderStatus.HEALTHY},
    )
    zero_data = _call_dynamic_conditions_with_intel(intel_zero)
    assert zero_data["availability_status"] == "AVAILABLE"
    assert zero_data["wave_height_m"] == 0.0
    assert zero_data["wind_speed_kmh"] == 0.0
    assert zero_data["wind_speed_kts"] == 0.0
    assert zero_data["ocean_current_velocity_kmh"] == 0.0
    assert zero_data["ocean_current_speed_kts"] == 0.0
    assert zero_data["visibility_km"] == 0.0
    assert zero_data["sea_surface_temperature_c"] is None
