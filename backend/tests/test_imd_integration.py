import os
from datetime import datetime, timezone
import pytest
from unittest.mock import MagicMock, patch
import requests

from database import SessionLocal
from connectors.imd import IMDProvider
from models.weather import WeatherObservation
from schemas.marine_provider import (
    DataFreshnessStatus,
    DataQualityStatus,
    MarineDataType,
    NormalizedMarineRecord,
    ProviderResponse,
    ProviderStatus,
)


def test_imd_environment_configuration():
    """Verify that IMDProvider correctly loads configuration from env or constructor."""
    provider = IMDProvider(api_key="mock_test_key", jwt_token="mock_test_jwt")
    assert provider.is_configured is True
    assert provider.provider_name == "IMD"
    assert "Authorization" in provider.get_auth_headers()
    assert "X-API-KEY" in provider.get_auth_headers()


def test_imd_auth_headers_generation():
    """Verify that Authorization: Bearer <JWT> and X-API-KEY headers are generated."""
    provider = IMDProvider(api_key="secret_key_123", jwt_token="jwt_token_456")
    headers = provider.get_auth_headers()
    
    assert headers["Authorization"] == "Bearer jwt_token_456"
    assert headers["X-API-KEY"] == "secret_key_123"
    assert headers["Accept"] == "application/json"


def test_imd_jwt_invalid_or_expired_handling():
    """Verify that 401 Invalid or expired JWT token is properly handled as AUTH_FAILURE."""
    provider = IMDProvider(api_key="mock_key", jwt_token="mock_jwt")

    mock_resp_1 = MagicMock()
    mock_resp_1.status_code = 401
    mock_resp_1.text = '{"error":"Invalid or expired JWT token"}'
    mock_resp_2 = MagicMock()
    mock_resp_2.status_code = 401
    mock_resp_2.text = '{"error":"Invalid or expired JWT token"}'

    provider.email = "test@example.com"
    provider.password = "test-password"

    with patch.object(provider, "_generate_jwt", return_value="refreshed_mock_jwt"), \
         patch.object(provider._session, "get", side_effect=[mock_resp_1, mock_resp_2]):
        res = provider.fetch_marine_data(latitude=17.6868, longitude=83.2185)
        assert res.status == ProviderStatus.AUTH_FAILURE
        assert "authentication failed" in res.error_message.lower()
        assert len(res.records) == 0


def test_imd_ip_whitelisting_detection():
    """Verify that 403 server IP restriction is detected and reported clearly."""
    provider = IMDProvider(api_key="mock_key", jwt_token="mock_jwt")

    mock_resp = MagicMock()
    mock_resp.status_code = 403
    mock_resp.text = '{"error":"Server IP not allowed / IP not in whitelist"}'

    with patch.object(provider._session, "get", return_value=mock_resp):
        res = provider.fetch_marine_data(latitude=17.6868, longitude=83.2185)
        assert res.status == ProviderStatus.AUTH_FAILURE
        assert "ip" in res.error_message.lower()
        assert "whitelist" in res.error_message.lower() or "restriction" in res.error_message.lower()


def test_imd_payload_normalization():
    """Verify that IMD observation JSON is accurately normalized into NormalizedMarineRecord list."""
    provider = IMDProvider(api_key="mock_key", jwt_token="mock_jwt")

    sample_payload = {
        "station_id": "IMD_VSK_01",
        "valid_time": "2026-09-07T12:00:00Z",
        "data": {
            "temperature": 29.5,
            "humidity": 78.0,
            "wind_speed": 22.4,
            "wind_direction": 140.0,
            "surface_pressure": 1011.2,
            "rainfall": 1.5,
            "visibility": 10.0,
        }
    }

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = sample_payload

    mock_resp.raise_for_status = MagicMock()
    mock_resp.url = "https://api.imd.gov.in/api/v1/seabulletin"
    with patch.object(provider._session, "get", return_value=mock_resp):
        res = provider.fetch_marine_data(latitude=17.6868, longitude=83.2185)
        assert res.status == ProviderStatus.HEALTHY
        assert len(res.records) >= 6

        param_dict = {r.parameter: r.value for r in res.records}
        assert param_dict["temperature"] == 29.5
        assert param_dict["humidity"] == 78.0
        assert param_dict["wind_speed"] == 22.4
        assert param_dict["pressure"] == 1011.2
        assert param_dict["precipitation"] == 1.5


def test_imd_eight_regional_bulletin_entries():
    """Regional IMD payloads are parsed as bulletins, not fabricated point observations."""
    provider = IMDProvider(api_key="mock_key", jwt_token="mock_jwt")
    regions = [
        {
            "Region": f"North Arabian Sea {index}",
            "Region Id": f"NAS-{index}",
            "Wind": "Mainly Northeasterly, 15 - 20 kts gusting 25 kts",
            "Weather": "Fair",
            "Visibility": "Good",
            "Sea Condition": "Moderate",
            "TTT Warning": "Nil",
            "Synoptic Situation": "No significant change",
            "Valid From": "2026-09-07T06:00:00Z",
            "Validity": "12 hours",
        }
        for index in range(1, 9)
    ]
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {"data": regions}

    mock_resp.raise_for_status = MagicMock()
    mock_resp.url = "https://api.imd.gov.in/api/v1/seabulletin"
    mock_resp.text = '{"data":[]}'
    with patch.object(provider._session, "get", return_value=mock_resp):
        res = provider.fetch_marine_data(latitude=17.6868, longitude=83.2185)

    assert res.status == ProviderStatus.HEALTHY
    assert res.records == []
    assert len(res.regional_bulletins) == 8
    bulletin = res.regional_bulletins[0]
    assert bulletin.region == "North Arabian Sea 1"
    assert bulletin.region_id == "NAS-1"
    assert bulletin.wind_direction == "Northeasterly"
    assert bulletin.wind_speed_min_knots == 15
    assert bulletin.wind_speed_max_knots == 20
    assert bulletin.gust_speed_knots == 25
    assert bulletin.original_wind_text == "Mainly Northeasterly, 15 - 20 kts gusting 25 kts"
    assert bulletin.weather == "Fair"
    assert bulletin.visibility == "Good"
    assert bulletin.sea_condition == "Moderate"
    assert bulletin.ttt_warning == "Nil"
    assert bulletin.synoptic_situation == "No significant change"
    assert bulletin.valid_from == "2026-09-07T06:00:00Z"
    assert bulletin.validity == "12 hours"
    assert bulletin.raw_data["Region"] == "North Arabian Sea 1"
    assert "latitude" not in bulletin.model_dump()
    assert "longitude" not in bulletin.model_dump()


def test_imd_regional_wind_variants_and_missing_fields():
    provider = IMDProvider(api_key="mock_key", jwt_token="mock_jwt")
    payload = [
        {"Region": "West", "Id": "W-1", "Wind": "Northwesterly 10-15 knots"},
        {"Region": "East", "Id": "E-1", "Wind": "Variable 5 kts"},
        {"Region": "South", "Id": "S-1", "Wind": None, "Weather": "Scattered rain"},
        {"Region": "Central", "Wind": "malformed wind text"},
    ]

    bulletins = provider._parse_regional_bulletins(payload, "2026-09-07T12:00:00Z")

    assert len(bulletins) == 4
    assert bulletins[0].wind_direction == "Northwesterly"
    assert bulletins[0].wind_speed_min_knots == 10
    assert bulletins[0].wind_speed_max_knots == 15
    assert bulletins[0].gust_speed_knots is None
    assert bulletins[1].wind_direction == "Variable"
    assert bulletins[1].wind_speed_min_knots == 5
    assert bulletins[1].wind_speed_max_knots == 5
    assert bulletins[2].wind_direction is None
    assert bulletins[2].weather == "Scattered rain"
    assert bulletins[3].original_wind_text == "malformed wind text"
    assert bulletins[3].wind_speed_min_knots is None


def test_imd_empty_and_malformed_regional_payload_statuses():
    provider = IMDProvider(api_key="mock_key", jwt_token="mock_jwt")

    empty_resp = MagicMock(status_code=200)
    empty_resp.json.return_value = {"data": []}
    empty_resp.raise_for_status = MagicMock()
    empty_resp.url = "https://api.imd.gov.in/api/v1/seabulletin"
    empty_resp.text = '{"data":[]}'
    with patch.object(provider._session, "get", return_value=empty_resp):
        empty = provider.fetch_marine_data(latitude=17.6868, longitude=83.2185)
    assert empty.status == ProviderStatus.NO_DATA
    assert empty.records == []
    assert empty.regional_bulletins == []

    malformed_resp = MagicMock(status_code=200)
    malformed_resp.json.return_value = {"unexpected": {"value": 123}}
    malformed_resp.raise_for_status = MagicMock()
    malformed_resp.url = "https://api.imd.gov.in/api/v1/seabulletin"
    malformed_resp.text = '{"unexpected":{"value":123}}'
    with patch.object(provider._session, "get", return_value=malformed_resp):
        malformed = provider.fetch_marine_data(latitude=17.6868, longitude=83.2185)
    assert malformed.status == ProviderStatus.INVALID_RESPONSE


def test_imd_database_persistence_and_retrieval():
    """Verify that normalized IMD records persist to the PostgreSQL weather_observations table."""
    db = SessionLocal()
    try:
        provider = IMDProvider(api_key="mock_key", jwt_token="mock_jwt")

        records = [
            NormalizedMarineRecord(
                parameter="temperature",
                value=28.5,
                unit="C",
                latitude=17.6868,
                longitude=83.2185,
                valid_time="2026-09-07T12:00:00Z",
                retrieved_at="2026-09-07T12:05:00Z",
                source="IMD",
                data_type=MarineDataType.OBSERVED,
                freshness_status=DataFreshnessStatus.FRESH,
                quality_status=DataQualityStatus.VALIDATED,
                confidence=0.90,
            ),
            NormalizedMarineRecord(
                parameter="humidity",
                value=80.0,
                unit="%",
                latitude=17.6868,
                longitude=83.2185,
                valid_time="2026-09-07T12:00:00Z",
                retrieved_at="2026-09-07T12:05:00Z",
                source="IMD",
                data_type=MarineDataType.OBSERVED,
                freshness_status=DataFreshnessStatus.FRESH,
                quality_status=DataQualityStatus.VALIDATED,
                confidence=0.90,
            ),
            NormalizedMarineRecord(
                parameter="wind_speed",
                value=18.0,
                unit="km/h",
                latitude=17.6868,
                longitude=83.2185,
                valid_time="2026-09-07T12:00:00Z",
                retrieved_at="2026-09-07T12:05:00Z",
                source="IMD",
                data_type=MarineDataType.OBSERVED,
                freshness_status=DataFreshnessStatus.FRESH,
                quality_status=DataQualityStatus.VALIDATED,
                confidence=0.90,
            ),
        ]

        obs = provider.persist_weather_observation(
            db=db,
            records=records,
            latitude=17.6868,
            longitude=83.2185,
        )

        assert obs is not None
        assert obs.id is not None
        assert obs.source == "IMD"
        assert obs.temperature_c == 28.5
        assert obs.humidity_percent == 80.0
        assert obs.wind_speed_kmh == 18.0

        # Query back from DB
        db_obs = db.query(WeatherObservation).filter(WeatherObservation.id == obs.id).first()
        assert db_obs is not None
        assert db_obs.temperature_c == 28.5
    finally:
        db.close()


def test_imd_real_api_request_status():
    """
    Makes a live call to the configured IMD API endpoint using dynamic user coordinates.
    Validates that the connector gracefully receives and classifies the server response
    (e.g., AUTH_FAILURE if JWT needs activation on portal, or HEALTHY if live).
    """
    provider = IMDProvider()
    if not provider.is_configured:
        pytest.skip("IMD credentials not configured in environment.")

    # Use dynamic coastal testing coordinates (e.g. 17.6868, 83.2185)
    lat, lon = 17.6868, 83.2185
    res = provider.fetch_marine_data(latitude=lat, longitude=lon)

    assert isinstance(res, ProviderResponse)
    assert res.provider_name == "IMD"
    assert res.status in (
        ProviderStatus.HEALTHY,
        ProviderStatus.AUTH_FAILURE,
        ProviderStatus.NO_DATA,
        ProviderStatus.UNAVAILABLE,
        ProviderStatus.TIMEOUT,
    )
