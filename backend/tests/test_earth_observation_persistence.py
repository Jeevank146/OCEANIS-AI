import os
import sys
from unittest.mock import MagicMock, patch
import pytest
from datetime import datetime, timezone
from dotenv import load_dotenv

backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)
load_dotenv(os.path.join(backend_dir, ".env"), override=False)

from database import SessionLocal
from models.earth_observation import EarthObservation
from connectors.earth_observation import EarthObservationConnector, classify_ocean_colour
from ingestion.earth_observation import EarthObservationIngestionService
from schemas.marine_provider import (
    DataFreshnessStatus,
    DataQualityStatus,
    MarineDataType,
    NormalizedMarineRecord,
)
from services.marine_data import MarineDataService


def test_classify_ocean_colour():
    """Unit test for bio-optical ocean colour classification."""
    assert classify_ocean_colour(None) is None
    assert "Deep Blue" in classify_ocean_colour(0.05)
    assert "Blue" in classify_ocean_colour(0.3)
    assert "Blue-Green" in classify_ocean_colour(1.0)
    assert "Greenish" in classify_ocean_colour(2.5)
    assert "Turbid" in classify_ocean_colour(6.0)


def test_earth_observation_configuration_status():
    """Verify Earth Observation connector detects configured credentials."""
    connector = EarthObservationConnector()
    assert connector.is_configured is True
    assert connector.source_name == "Copernicus Marine / Sentinel-3 EO"


def test_earth_observation_real_data_retrieval_and_postgres_persistence():
    """
    End-to-end integration test:
    Real satellite Chlorophyll-a retrieval -> Normalization -> PostgreSQL persistence -> Duplicate protection -> DB retrieval.
    """
    db = SessionLocal()
    lat = 17.6868
    lon = 83.2185

    try:
        # 1. Clean prior test rows
        db.query(EarthObservation).filter(
            EarthObservation.source == "Copernicus Marine / Sentinel-3 EO"
        ).delete()
        db.commit()

        connector = EarthObservationConnector()
        service = EarthObservationIngestionService(connector=connector)

        # 2. Ingest real satellite data (1st call bypasses cache to verify live retrieval)
        res1 = service.ingest(db=db, latitude=lat, longitude=lon, use_cache=False)

        assert res1 is not None
        assert res1.get("source") == "Copernicus Marine / Sentinel-3 EO"
        assert res1.get("data_type") == "SATELLITE_DIRECT"
        assert res1.get("quality_flag") == "VALIDATED"

        measurements = res1.get("measurements", {})
        assert measurements.get("chlorophyll_a_mg_m3") is not None
        assert measurements.get("chlorophyll_a_mg_m3") > 0.0
        assert measurements.get("ocean_colour") is not None

        metadata = res1.get("metadata", {})
        assert metadata.get("dataset_id") == "cmems_obs-oc_glo_bgc-plankton_nrt_l4-gapfree-multi-4km_P1D"
        assert "Sentinel-3" in metadata.get("satellite_platform", "")
        param_sources = metadata.get("parameter_sources", {})
        assert param_sources.get("chlorophyll_a_mg_m3") == "Copernicus Marine / Sentinel-3 EO"
        if measurements.get("sea_surface_temperature_c") is not None:
            assert param_sources.get("sea_surface_temperature_c") == "Open-Meteo Marine"

        obs_id_1 = res1.get("observation_id")
        assert obs_id_1 is not None

        # 3. Verify PostgreSQL Persistence
        persisted = (
            db.query(EarthObservation)
            .filter(EarthObservation.source == "Copernicus Marine / Sentinel-3 EO", EarthObservation.latitude >= 17.0, EarthObservation.latitude <= 18.0)
            .all()
        )
        assert len(persisted) == 1
        row = persisted[0]
        assert row.id == obs_id_1
        assert row.chlorophyll_a_mg_m3 == measurements.get("chlorophyll_a_mg_m3")
        assert row.ocean_colour == measurements.get("ocean_colour")
        assert row.satellite_platform is not None
        assert row.sensor_instrument == "OLCI, VIIRS, MODIS"

        # 4. Duplicate Protection Verification (2nd live call with use_cache=False must update, not duplicate)
        res2 = service.ingest(db=db, latitude=lat, longitude=lon, use_cache=False)
        obs_id_2 = res2.get("observation_id")
        assert obs_id_2 == obs_id_1

        persisted_after = (
            db.query(EarthObservation)
            .filter(
                EarthObservation.source == "Copernicus Marine / Sentinel-3 EO",
                EarthObservation.latitude >= 17.0, EarthObservation.latitude <= 18.0,
            )
            .all()
        )
        assert len(persisted_after) == 1, f"Duplicate rows created! ({len(persisted_after)} != 1)"

        # 5. Cache-First Verification (freshly ingested Sentinel-3 row should be served from EO cache)
        res_cached = service.ingest(db=db, latitude=lat, longitude=lon, use_cache=True)
        assert "Database Cache" in res_cached.get("source", "")
        assert "Sentinel-3" in res_cached.get("source", "")
        assert res_cached.get("observation_id") == obs_id_1

        # 6. Database Retrieval Test
        retrieved_row = (
            db.query(EarthObservation)
            .filter(EarthObservation.id == obs_id_1)
            .first()
        )
        assert retrieved_row is not None
        assert retrieved_row.chlorophyll_a_mg_m3 > 0.0
        assert retrieved_row.source == "Copernicus Marine / Sentinel-3 EO"

    finally:
        db.close()


def test_earth_observation_invalid_coordinates():
    """Verify connector and validation properly handle out-of-range coordinates."""
    connector = EarthObservationConnector()
    # Invalid latitude
    with pytest.raises(Exception):
        connector.fetch(latitude=120.0, longitude=83.2185)


def test_earth_observation_credential_env_mapping(monkeypatch):
    """Verify COPERNICUS_* env mapping, COPERNICUSMARINE_SERVICE_* fallback, and fallback URL loading."""
    monkeypatch.setenv("COPERNICUS_USERNAME", "  eo_user_primary  ")
    monkeypatch.setenv("COPERNICUS_PASSWORD", "  eo_pass_primary  ")
    monkeypatch.setenv("COPERNICUS_ENABLED", "true")
    monkeypatch.setenv("FALLBACK_MARINE_API_URL", "http://marine-api.open-meteo.com/v1/marine")
    monkeypatch.setenv("FALLBACK_WEATHER_API_URL", "https://api.open-meteo.com/v1/forecast")
    monkeypatch.delenv("COPERNICUSMARINE_SERVICE_USERNAME", raising=False)
    monkeypatch.delenv("COPERNICUSMARINE_SERVICE_PASSWORD", raising=False)

    connector = EarthObservationConnector()
    assert connector.is_configured is True
    assert connector.username == "eo_user_primary"
    assert connector.password == "eo_pass_primary"
    assert connector.marine_url == "http://marine-api.open-meteo.com/v1/marine"
    assert connector.atmosphere_url == "https://api.open-meteo.com/v1/forecast"

    monkeypatch.setenv("COPERNICUS_USERNAME", "   ")
    monkeypatch.setenv("COPERNICUS_PASSWORD", "")
    monkeypatch.setenv("COPERNICUSMARINE_SERVICE_USERNAME", "  toolbox_eo_user  ")
    monkeypatch.setenv("COPERNICUSMARINE_SERVICE_PASSWORD", "  toolbox_eo_pass  ")

    fallback_connector = EarthObservationConnector()
    assert fallback_connector.is_configured is True
    assert fallback_connector.username == "toolbox_eo_user"
    assert fallback_connector.password == "toolbox_eo_pass"


def test_earth_observation_disabled_via_env(monkeypatch):
    """Verify COPERNICUS_ENABLED=false skips Copernicus CHL and never labels Open-Meteo data as Sentinel-3."""
    monkeypatch.setenv("COPERNICUS_USERNAME", "mock_user")
    monkeypatch.setenv("COPERNICUS_PASSWORD", "mock_pass")
    monkeypatch.setenv("COPERNICUS_ENABLED", "false")

    connector = EarthObservationConnector()
    assert connector.enabled is False
    assert connector.is_configured is False

    atmo_resp = MagicMock(status_code=200)
    atmo_resp.json.return_value = {
        "current": {"time": "2026-12-10T12:00", "cloud_cover": 15.0, "shortwave_radiation": 520.0}
    }
    marine_resp = MagicMock(status_code=200)
    marine_resp.json.return_value = {
        "current": {"time": "2026-12-10T12:00", "sea_surface_temperature": 27.4}
    }

    with patch("copernicusmarine.open_dataset") as mock_open, \
         patch("connectors.earth_observation.requests.get", side_effect=[atmo_resp, marine_resp]):
        raw = connector.fetch(latitude=17.6868, longitude=83.2185)
        normalized = connector.normalize(raw)

    mock_open.assert_not_called()
    assert normalized["source"] == EarthObservationConnector.FALLBACK_SOURCE_NAME
    assert "sentinel-3" not in normalized["source"].lower()
    assert "copernicus" not in normalized["source"].lower()
    assert normalized["metadata"]["satellite_platform"] is None
    assert normalized["metadata"]["dataset_id"] is None
    assert normalized["measurements"]["chlorophyll_a_mg_m3"] is None
    assert normalized["measurements"]["sea_surface_temperature_c"] == 27.4
    assert normalized["metadata"]["parameter_sources"]["sea_surface_temperature_c"] == "Open-Meteo Marine"
    assert normalized["metadata"]["parameter_sources"]["cloud_cover_percent"] == "Open-Meteo Weather"
    assert normalized["metadata"]["parameter_sources"]["solar_radiation_w_m2"] == "Open-Meteo Weather"


def test_earth_observation_ancillary_provenance_and_no_misattribution_on_chl_failure():
    """Verify per-parameter provenance when CHL succeeds, and no Sentinel-3 attribution when CHL fails."""
    connector = EarthObservationConnector(username="mock_user", password="mock_pass", enabled=True)

    # 1. Mixed satellite CHL + Open-Meteo ancillary SST/radiation preserves per-parameter provenance
    mixed_raw = {
        "latitude": 17.6868,
        "longitude": 83.2185,
        "product_type": "SST_AND_OPTICAL",
        "retrieved_at": "2026-12-10T12:00:00+00:00",
        "chlorophyll": {
            "lat": 17.65,
            "lon": 83.25,
            "chl": 0.42,
            "uncertainty": 18.5,
            "observed_at": "2026-12-09T00:00:00+00:00",
        },
        "atmosphere": {
            "current": {"time": "2026-12-10T12:00", "cloud_cover": 22.0, "shortwave_radiation": 410.0}
        },
        "marine": {
            "current": {"time": "2026-12-10T12:00", "sea_surface_temperature": 27.9}
        },
    }
    mixed_norm = connector.normalize(mixed_raw)
    assert mixed_norm["source"] == "Copernicus Marine / Sentinel-3 EO"
    assert mixed_norm["data_type"] == "SATELLITE_DIRECT"
    assert mixed_norm["measurements"]["chlorophyll_a_mg_m3"] == 0.42
    assert mixed_norm["measurements"]["sea_surface_temperature_c"] == 27.9
    param_sources = mixed_norm["metadata"]["parameter_sources"]
    assert param_sources["chlorophyll_a_mg_m3"] == "Copernicus Marine / Sentinel-3 EO"
    assert param_sources["ocean_colour"] == "Copernicus Marine / Sentinel-3 EO"
    assert param_sources["sea_surface_temperature_c"] == "Open-Meteo Marine"
    assert param_sources["cloud_cover_percent"] == "Open-Meteo Weather"
    assert param_sources["solar_radiation_w_m2"] == "Open-Meteo Weather"

    # 2. When CHL retrieval fails, Open-Meteo data must never be labeled as Sentinel-3 / Copernicus
    atmo_resp = MagicMock(status_code=200)
    atmo_resp.json.return_value = {
        "current": {"time": "2026-12-10T12:00", "cloud_cover": 10.0, "shortwave_radiation": 600.0}
    }
    marine_resp = MagicMock(status_code=200)
    marine_resp.json.return_value = {
        "current": {"time": "2026-12-10T12:00", "sea_surface_temperature": 28.1}
    }
    with patch("copernicusmarine.open_dataset", side_effect=RuntimeError("CMEMS EO timeout")), \
         patch("connectors.earth_observation.requests.get", side_effect=[atmo_resp, marine_resp]):
        failed_raw = connector.fetch(latitude=17.6868, longitude=83.2185)
        failed_norm = connector.normalize(failed_raw)

    assert failed_norm["source"] == EarthObservationConnector.FALLBACK_SOURCE_NAME
    assert "sentinel-3" not in failed_norm["source"].lower()
    assert "copernicus" not in failed_norm["source"].lower()
    assert failed_norm["data_type"] == "OBSERVATION_ASSIMILATION"
    assert failed_norm["metadata"]["satellite_platform"] is None
    assert failed_norm["metadata"]["dataset_id"] is None
    assert failed_norm["measurements"]["chlorophyll_a_mg_m3"] is None
    assert failed_norm["measurements"]["sea_surface_temperature_c"] == 28.1


def test_earth_observation_cache_isolation_from_copernicus_marine():
    """Verify Copernicus Marine physics/fallback rows do not pollute EO cache or persist as Sentinel-3 EO."""
    db = SessionLocal()
    # Isolated coastal coordinates (off Gopalpur coast) to avoid clashing with Vizag test rows
    lat, lon = 19.25, 84.95
    now = datetime.now(timezone.utc)
    inserted_ids = []
    try:
        # 1. Insert a fresh non-EO "Copernicus Marine" row into earth_observations
        polluting_row = EarthObservation(
            latitude=lat,
            longitude=lon,
            observed_at=now,
            retrieved_at=now,
            source="Copernicus Marine",
            product_type="BIO_OPTICS_AND_THERMAL",
            chlorophyll_a_mg_m3=0.55,
            sea_surface_temperature_c=27.5,
            data_type="OBSERVATION",
            quality_flag="VALIDATED",
        )
        db.add(polluting_row)
        db.commit()
        db.refresh(polluting_row)
        inserted_ids.append(polluting_row.id)

        # 2. EarthObservationIngestionService cache lookup must ignore "Copernicus Marine" physics rows
        mock_connector = MagicMock(spec=EarthObservationConnector)
        mock_connector.source_name = "Copernicus Marine / Sentinel-3 EO"
        mock_connector.fetch.return_value = {"mock": True}
        mock_connector.normalize.return_value = {
            "source": "Copernicus Marine / Sentinel-3 EO",
            "product_type": "SST_AND_OPTICAL",
            "observed_at": now.isoformat(),
            "retrieved_at": now.isoformat(),
            "data_type": "SATELLITE_DIRECT",
            "quality_flag": "VALIDATED",
            "location": {"latitude": lat, "longitude": lon},
            "measurements": {
                "sea_surface_temperature_c": 27.8,
                "chlorophyll_a_mg_m3": 0.31,
                "ocean_colour": "Blue (Low Chlorophyll / High Clarity)",
                "cloud_cover_percent": 12.0,
                "solar_radiation_w_m2": 450.0,
            },
            "metadata": {
                "satellite_platform": "Sentinel-3A/B OLCI, Suomi-NPP VIIRS, Aqua MODIS",
                "sensor_instrument": "OLCI, VIIRS, MODIS",
                "source_url": EarthObservationConnector.PRODUCT_URL,
                "source_timezone": "UTC",
            },
        }

        eo_service = EarthObservationIngestionService(connector=mock_connector)
        res = eo_service.ingest(db=db, latitude=lat, longitude=lon, use_cache=True)
        assert mock_connector.fetch.call_count == 1
        assert res["source"] == "Copernicus Marine / Sentinel-3 EO"
        if res.get("observation_id"):
            inserted_ids.append(res["observation_id"])

        # 3. MarineDataService._persist_records must NOT save Fallback/Copernicus Marine physics SST into earth_observations
        marine_service = MarineDataService()
        before_count = (
            db.query(EarthObservation)
            .filter(
                EarthObservation.latitude == lat,
                EarthObservation.longitude == lon,
                EarthObservation.source == "Fallback (Open-Meteo / GFS)",
            )
            .count()
        )
        marine_service._persist_records(
            db=db,
            latitude=lat,
            longitude=lon,
            records=[
                NormalizedMarineRecord(
                    parameter="sea_surface_temperature",
                    value=28.0,
                    unit="C",
                    latitude=lat,
                    longitude=lon,
                    valid_time=now.isoformat(),
                    retrieved_at=now.isoformat(),
                    source="Fallback (Open-Meteo / GFS)",
                    data_type=MarineDataType.MODEL,
                    freshness_status=DataFreshnessStatus.FRESH,
                    quality_status=DataQualityStatus.VALIDATED,
                )
            ],
            current_time=now,
        )
        after_count = (
            db.query(EarthObservation)
            .filter(
                EarthObservation.latitude == lat,
                EarthObservation.longitude == lon,
                EarthObservation.source == "Fallback (Open-Meteo / GFS)",
            )
            .count()
        )
        assert after_count == before_count
    finally:
        if inserted_ids:
            db.query(EarthObservation).filter(EarthObservation.id.in_(inserted_ids)).delete(synchronize_session=False)
            db.commit()
        db.close()


if __name__ == "__main__":
    test_classify_ocean_colour()
    test_earth_observation_configuration_status()
    test_earth_observation_real_data_retrieval_and_postgres_persistence()
    print("ALL EARTH OBSERVATION TESTS PASSED!")
