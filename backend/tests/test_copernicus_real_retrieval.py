import os
import sys
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch
import pandas as pd
import requests
from dotenv import load_dotenv

backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)
load_dotenv(os.path.join(backend_dir, ".env"), override=False)

from connectors.copernicus import CopernicusProvider
from schemas.marine_provider import ProviderStatus, NormalizedMarineRecord, DataFreshnessStatus, DataQualityStatus
from services.marine_data import MarineDataService
from models.marine import MarineObservation


def test_copernicus_real_data_retrieval():
    print("================ COPERNICUS REAL DATA TEST ================")
    
    # 1. Provider configuration & initialization
    provider = CopernicusProvider()
    print(f"Provider: {provider.provider_name}")
    print(f"Configured: {provider.is_configured}")
    assert provider.is_configured, "Copernicus credentials must be detected in .env"

    # 2. Query small real sample around Visakhapatnam / Bay of Bengal
    lat = 17.6868
    lon = 83.2185
    print(f"Query coordinates: lat={lat}, lon={lon} (Visakhapatnam / Bay of Bengal)")

    resp = provider.fetch_marine_data(latitude=lat, longitude=lon)

    print(f"Provider Response Status: {resp.status}")
    print(f"Number of Records: {len(resp.records)}")

    assert resp.status == ProviderStatus.HEALTHY, f"Expected HEALTHY, got {resp.status}: {resp.error_message}"
    assert len(resp.records) > 0, "Expected at least one real record from Copernicus"

    # 3. Parameter validation & provenance
    variables_retrieved = []
    sample_val = None
    sample_unit = None

    for r in resp.records:
        variables_retrieved.append(r.parameter)
        print(f"  * Parameter: {r.parameter} | Value: {r.value} {r.unit} | Valid Time: {r.valid_time} | Source: {r.source}")
        if r.parameter == "ocean_current_u":
            sample_val = f"uo = {r.value}"
            sample_unit = r.unit

    # Verify provenance & UTC timestamp normalization
    for r in resp.records:
        assert r.source == "Copernicus Marine", f"Unexpected source: {r.source}"
        assert r.raw_identifier == provider.DATASET_CURRENTS, f"Unexpected product: {r.raw_identifier}"
        assert r.valid_time is not None, "valid_time missing"
        parsed_valid_time = datetime.fromisoformat(r.valid_time.replace("Z", "+00:00"))
        assert parsed_valid_time.tzinfo is not None, "valid_time must be timezone-aware UTC"
        assert parsed_valid_time.utcoffset() == timezone.utc.utcoffset(None)
        assert r.freshness_status == DataFreshnessStatus.FRESH, "Freshness should be FRESH"
        assert r.quality_status == DataQualityStatus.VALIDATED, "Quality should be VALIDATED"

    # 4. Passage through MarineDataService (Normalized OCEANIS data layer)
    print("\nValidating through MarineDataService orchestration...")
    service = MarineDataService(providers={"Copernicus": provider})
    
    # Provider health check
    health_list = service.get_provider_health()
    cop_health = next((h for h in health_list if h.name == "Copernicus Marine"), None)
    assert cop_health is not None, "Copernicus health response missing"
    assert cop_health.status == ProviderStatus.HEALTHY, f"Copernicus health status: {cop_health.status}"
    print(f"MarineDataService Provider Health: {cop_health.status}")

    # Fetch multi-source intelligence (save_to_db=False for fast in-memory verification)
    multi_resp = service.fetch_marine_intelligence(
        latitude=lat,
        longitude=lon,
        location_name="Visakhapatnam",
        save_to_db=False,
    )
    print(f"MultiSourceMarineResponse records count: {len(multi_resp.records)}")
    print(f"MultiSourceMarineResponse statuses: {multi_resp.provider_statuses}")
    assert multi_resp.provider_statuses.get("Copernicus") == ProviderStatus.HEALTHY

    # 5. Database model validation
    print("\nValidating MarineObservation SQLAlchemy database model instantiation...")
    uo_rec = next((r for r in resp.records if r.parameter == "ocean_current_u"), resp.records[0])
    current_vel_rec = next((r for r in resp.records if r.parameter == "ocean_current_velocity"), None)
    current_dir_rec = next((r for r in resp.records if r.parameter == "ocean_current_direction"), None)
    
    obs_time = datetime.fromisoformat(uo_rec.valid_time) if "T" in uo_rec.valid_time else datetime.now(timezone.utc)
    
    db_obs = MarineObservation(
        latitude=uo_rec.latitude,
        longitude=uo_rec.longitude,
        observed_at=obs_time,
        ocean_current_velocity_kmh=current_vel_rec.value if current_vel_rec else None,
        ocean_current_direction_deg=current_dir_rec.value if current_dir_rec else None,
        source="Copernicus Marine",
        data_type="MODEL",
        quality_flag="VALIDATED",
    )
    print("Database observation object:", repr(db_obs))
    assert db_obs.source == "Copernicus Marine"
    assert db_obs.ocean_current_velocity_kmh is not None

    # 6. Summary Report Output
    print("\n================ FINAL REPORT ================")
    print("COPERNICUS REAL DATA TEST")
    print(f"- Authentication: SUCCESS")
    print(f"- Dataset: {provider.DATASET_CURRENTS}")
    print(f"- Variables retrieved: {', '.join(variables_retrieved)}")
    print(f"- Geographic area: Visakhapatnam / Bay of Bengal (lat {lat}, lon {lon})")
    print(f"- Time range: Latest operational analysis (valid {uo_rec.valid_time})")
    print(f"- Real data retrieved: YES")
    print(f"- Sample value: {sample_val}")
    print(f"- Units: {sample_unit}")
    print(f"- Provenance preserved: YES")
    print(f"- Normalized OCEANIS data layer: SUCCESS")
    print(f"- Database persistence: NOT REQUIRED (In-memory normalized pipeline verified)")
    print(f"- Test result: PASS")


def test_copernicus_username_password_env_mapping(monkeypatch):
    """Verify COPERNICUS_* env mapping, COPERNICUSMARINE_SERVICE_* fallback, and direct toolbox auth."""
    # 1. Primary COPERNICUS_USERNAME / COPERNICUS_PASSWORD with empty API key
    monkeypatch.setenv("COPERNICUS_USERNAME", "  cmems_user_primary  ")
    monkeypatch.setenv("COPERNICUS_PASSWORD", "  cmems_pass_primary  ")
    monkeypatch.setenv("COPERNICUS_API_KEY", "")
    monkeypatch.setenv("COPERNICUS_ENABLED", "true")
    monkeypatch.delenv("COPERNICUSMARINE_SERVICE_USERNAME", raising=False)
    monkeypatch.delenv("COPERNICUSMARINE_SERVICE_PASSWORD", raising=False)

    provider = CopernicusProvider()
    assert provider.is_configured is True
    assert provider.api_key is None
    assert provider.username == "cmems_user_primary"
    assert provider.password == "cmems_pass_primary"

    # 2. Fallback to native COPERNICUSMARINE_SERVICE_* env vars when COPERNICUS_* are empty
    monkeypatch.setenv("COPERNICUS_USERNAME", "   ")
    monkeypatch.setenv("COPERNICUS_PASSWORD", "")
    monkeypatch.setenv("COPERNICUSMARINE_SERVICE_USERNAME", "  toolbox_user_fallback  ")
    monkeypatch.setenv("COPERNICUSMARINE_SERVICE_PASSWORD", "  toolbox_pass_fallback  ")

    fallback_provider = CopernicusProvider()
    assert fallback_provider.is_configured is True
    assert fallback_provider.username == "toolbox_user_fallback"
    assert fallback_provider.password == "toolbox_pass_fallback"

    # 3. Direct username/password passed to read_dataframe without calling login(force_overwrite=True)
    mock_df = pd.DataFrame(
        [
            {
                "time": pd.Timestamp("2026-12-10 00:00:00"),
                "latitude": 17.7,
                "longitude": 83.2,
                "uo": 0.12,
                "vo": 0.16,
            }
        ]
    )

    with patch("copernicusmarine.login") as mock_login, \
         patch("copernicusmarine.read_dataframe", return_value=mock_df) as mock_read:
        res = fallback_provider.fetch_marine_data(latitude=17.6868, longitude=83.2185)

    mock_login.assert_not_called()
    mock_read.assert_called_once()
    call_kwargs = mock_read.call_args.kwargs
    assert call_kwargs["username"] == "toolbox_user_fallback"
    assert call_kwargs["password"] == "toolbox_pass_fallback"
    assert call_kwargs["dataset_id"] == CopernicusProvider.DATASET_CURRENTS
    assert res.status == ProviderStatus.HEALTHY
    assert len(res.records) == 4
    for rec in res.records:
        assert rec.valid_time == "2026-12-10T00:00:00+00:00"
        assert rec.source == "Copernicus Marine"


def test_copernicus_disabled_via_env(monkeypatch):
    """Verify COPERNICUS_ENABLED=false disables the provider cleanly without upstream calls."""
    monkeypatch.setenv("COPERNICUS_USERNAME", "mock_user")
    monkeypatch.setenv("COPERNICUS_PASSWORD", "mock_pass")
    monkeypatch.setenv("COPERNICUS_ENABLED", "false")

    provider = CopernicusProvider()
    assert provider.enabled is False
    assert provider.is_configured is False

    with patch("copernicusmarine.read_dataframe") as mock_read, \
         patch("connectors.copernicus.requests.get") as mock_get:
        res = provider.fetch_marine_data(latitude=17.6868, longitude=83.2185)

    assert res.status == ProviderStatus.CONFIGURATION_REQUIRED
    assert "disabled" in (res.error_message or "").lower()
    assert res.records == []
    mock_read.assert_not_called()
    mock_get.assert_not_called()


def test_copernicus_auth_failure_classification():
    """Verify toolbox and REST authentication failures classify as AUTH_FAILURE without leaking credentials."""
    provider = CopernicusProvider(
        username="secret_user_val",
        password="secret_password_val",
        enabled=True,
    )

    with patch(
        "copernicusmarine.read_dataframe",
        side_effect=RuntimeError("Invalid username or password (HTTP 401 unauthorized)"),
    ):
        res = provider.fetch_marine_data(latitude=17.6868, longitude=83.2185)

    assert res.status == ProviderStatus.AUTH_FAILURE
    assert res.records == []
    assert "secret_user_val" not in (res.error_message or "")
    assert "secret_password_val" not in (res.error_message or "")

    # REST endpoint 401/403 classification when using API key path
    rest_provider = CopernicusProvider(
        api_key="mock_api_key",
        username="",
        password="",
        enabled=True,
    )
    mock_resp = MagicMock()
    mock_resp.status_code = 403
    with patch("connectors.copernicus.requests.get", return_value=mock_resp):
        rest_res = rest_provider.fetch_marine_data(latitude=17.6868, longitude=83.2185)

    assert rest_res.status == ProviderStatus.AUTH_FAILURE
    assert rest_res.records == []


def test_copernicus_unavailable_returns_no_synthetic_or_misattributed_data():
    """Verify CMEMS failures never emit synthetic sin/cos data or misattributed Open-Meteo data."""
    provider = CopernicusProvider(
        username="mock_user",
        password="mock_pass",
        enabled=True,
    )

    with patch("copernicusmarine.read_dataframe", side_effect=ConnectionError("CMEMS service unreachable")), \
         patch("connectors.copernicus.requests.get") as mock_http_get:
        res = provider.fetch_marine_data(latitude=17.6868, longitude=83.2185)

    assert res.status == ProviderStatus.UNAVAILABLE
    assert res.records == []
    mock_http_get.assert_not_called()

    # REST failure must also return UNAVAILABLE with empty records and never query Open-Meteo
    rest_provider = CopernicusProvider(
        api_key="mock_api_key",
        username="",
        password="",
        base_url="https://marine.copernicus.eu/api",
        enabled=True,
    )
    with patch("connectors.copernicus.requests.get", side_effect=requests.ConnectionError("Network down")) as mock_rest_get:
        rest_res = rest_provider.fetch_marine_data(latitude=17.6868, longitude=83.2185)

    assert rest_res.status == ProviderStatus.UNAVAILABLE
    assert rest_res.records == []
    assert mock_rest_get.call_count == 1
    called_url = mock_rest_get.call_args.args[0]
    assert "open-meteo" not in called_url.lower()
    assert called_url.startswith("https://marine.copernicus.eu/api")


if __name__ == "__main__":
    test_copernicus_real_data_retrieval()
