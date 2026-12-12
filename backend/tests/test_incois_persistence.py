import os
import sys
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch
import numpy as np
from dotenv import load_dotenv

backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)
load_dotenv(os.path.join(backend_dir, ".env"), override=False)

from database import SessionLocal
from models.marine import MarineObservation
from connectors.incois import INCOISProvider, _safe_float
from services.marine_data import MarineDataService
from services.validation import DataValidator
from schemas.marine_provider import (
    DataFreshnessStatus,
    DataQualityStatus,
    MarineDataType,
    NormalizedMarineRecord,
    ProviderStatus,
)


def test_incois_persistence():
    """
    Verify live INCOIS HYCOM + WW3 retrieval, independent UTC CF timestamps,
    swell_wave_direction, DataValidator acceptance, PostgreSQL persistence,
    duplicate protection, and DB read-back (cleaning up only rows created by this test).
    """
    provider = INCOISProvider()
    assert provider.provider_name == "INCOIS"
    assert provider.is_configured is True

    # Isolated coastal Bay of Bengal point off Visakhapatnam
    lat = 17.6250
    lon = 83.3250
    location_name = "Visakhapatnam Offshore"
    now_utc = datetime.now(timezone.utc)

    # 1. Direct live retrieval verification
    res = provider.fetch_marine_data(latitude=lat, longitude=lon)
    assert res.status == ProviderStatus.HEALTHY, f"Expected HEALTHY, got {res.status}: {res.error_message}"
    assert len(res.records) >= 10

    records_by_param = {r.parameter: r for r in res.records}

    # HYCOM currents + SST
    for param in ("ocean_current_u", "ocean_current_v", "ocean_current_velocity", "ocean_current_direction", "sea_surface_temperature"):
        assert param in records_by_param, f"Missing HYCOM parameter: {param}"
        assert records_by_param[param].source == "INCOIS"

    # WW3 wave + swell + swell direction (PDI00)
    for param in ("wave_height", "wave_direction", "wave_period", "swell_wave_height", "swell_wave_period", "swell_wave_direction"):
        assert param in records_by_param, f"Missing WW3 parameter: {param}"
        assert records_by_param[param].source == "INCOIS"

    # Verify independent accurate UTC timestamps near current UTC time
    hycom_dt = datetime.fromisoformat(records_by_param["ocean_current_velocity"].valid_time.replace("Z", "+00:00"))
    ww3_dt = datetime.fromisoformat(records_by_param["wave_height"].valid_time.replace("Z", "+00:00"))
    assert hycom_dt.tzinfo is not None and hycom_dt.utcoffset() == timezone.utc.utcoffset(None)
    assert ww3_dt.tzinfo is not None and ww3_dt.utcoffset() == timezone.utc.utcoffset(None)
    assert abs((hycom_dt - now_utc).total_seconds()) <= 12 * 3600, f"HYCOM valid_time not near current time: {hycom_dt}"
    assert abs((ww3_dt - now_utc).total_seconds()) <= 12 * 3600, f"WW3 valid_time not near current time: {ww3_dt}"

    # Verify DataValidator accepts every live INCOIS record
    valid_recs, rejected_recs = DataValidator.filter_and_validate_records(res.records)
    assert len(rejected_recs) == 0, f"Unexpected rejected INCOIS records: {rejected_recs}"
    assert len(valid_recs) == len(res.records)

    # 2. PostgreSQL persistence, duplicate protection, and read-back (non-destructive)
    db = SessionLocal()
    existing_ids = {
        row_id
        for (row_id,) in db.query(MarineObservation.id)
        .filter(
            MarineObservation.latitude == lat,
            MarineObservation.longitude == lon,
            MarineObservation.source == "INCOIS",
        )
        .all()
    }
    created_ids = []
    try:
        service = MarineDataService(providers={"INCOIS": provider})

        # First ingest persists to marine_observations
        intel_1 = service.fetch_marine_intelligence(
            latitude=lat,
            longitude=lon,
            db=db,
            save_to_db=True,
            use_cache=False,
            location_name=location_name,
        )
        assert intel_1.provider_statuses.get("INCOIS") == ProviderStatus.HEALTHY
        assert len(intel_1.records) >= 11

        after_first = (
            db.query(MarineObservation)
            .filter(
                MarineObservation.latitude == lat,
                MarineObservation.longitude == lon,
                MarineObservation.source == "INCOIS",
            )
            .all()
        )
        created_rows_1 = [r for r in after_first if r.id not in existing_ids]
        created_ids = [r.id for r in created_rows_1]
        assert len(created_rows_1) == 1, f"Expected 1 newly persisted INCOIS row, got {len(created_rows_1)}"

        persisted = created_rows_1[0]
        assert persisted.source == "INCOIS"
        assert persisted.wave_height_m is not None
        assert persisted.swell_wave_direction_deg is not None
        assert persisted.ocean_current_velocity_kmh is not None
        assert persisted.sea_surface_temperature_c is not None

        # Second ingest must hit duplicate protection and NOT create a second row
        intel_2 = service.fetch_marine_intelligence(
            latitude=lat,
            longitude=lon,
            db=db,
            save_to_db=True,
            use_cache=False,
            location_name=location_name,
        )
        assert intel_2.provider_statuses.get("INCOIS") == ProviderStatus.HEALTHY

        after_second = (
            db.query(MarineObservation)
            .filter(
                MarineObservation.latitude == lat,
                MarineObservation.longitude == lon,
                MarineObservation.source == "INCOIS",
            )
            .all()
        )
        created_rows_2 = [r for r in after_second if r.id not in existing_ids]
        created_ids = [r.id for r in created_rows_2]
        assert len(created_rows_2) == 1, f"Duplicate INCOIS rows created: {len(created_rows_2)}"

        # Read-back verification
        read_back = db.query(MarineObservation).filter(MarineObservation.id == persisted.id).first()
        assert read_back is not None
        assert read_back.wave_height_m == persisted.wave_height_m
        assert read_back.swell_wave_direction_deg == persisted.swell_wave_direction_deg
        assert read_back.ocean_current_velocity_kmh == persisted.ocean_current_velocity_kmh
    finally:
        if created_ids:
            db.query(MarineObservation).filter(MarineObservation.id.in_(created_ids)).delete(synchronize_session=False)
            db.commit()
        db.close()


def test_incois_configuration_and_disabled_env(monkeypatch):
    """Verify INCOIS_ENABLED parsing, optional API key, and INCOIS_BASE_URL RSMC endpoint resolution."""
    monkeypatch.setenv("INCOIS_ENABLED", "  false ")
    monkeypatch.setenv("INCOIS_API_KEY", "  ")
    monkeypatch.setenv("INCOIS_BASE_URL", "https://incois.gov.in/portal/datainfo")

    disabled = INCOISProvider()
    assert disabled.enabled is False
    assert disabled.is_configured is False
    assert disabled.api_key is None
    assert disabled._resolve_rsmc_portal_url() == INCOISProvider.RSMC_PORTAL_URL

    with patch.object(disabled, "_fetch_from_rsmc_netcdf") as mock_fetch:
        res = disabled.fetch_marine_data(latitude=17.6868, longitude=83.2185)
    assert res.status == ProviderStatus.CONFIGURATION_REQUIRED
    assert res.records == []
    mock_fetch.assert_not_called()

    for truthy in ("true", "1", "yes", " YES "):
        monkeypatch.setenv("INCOIS_ENABLED", truthy)
        p = INCOISProvider()
        assert p.enabled is True
        assert p.is_configured is True

    # Constructor enabled override takes precedence
    assert INCOISProvider(enabled=False).is_configured is False

    # Valid RSMC endpoint in INCOIS_BASE_URL is respected
    custom_rsmc = "https://www.incois.gov.in/oceanservices/rsmc_download.jsp?custom=1"
    monkeypatch.setenv("INCOIS_BASE_URL", f"  {custom_rsmc}  ")
    assert INCOISProvider()._resolve_rsmc_portal_url() == custom_rsmc


def test_incois_tls_verification_and_timeout():
    """Verify RSMC portal discovery uses verify=True and self.timeout."""
    provider = INCOISProvider(timeout_seconds=17, enabled=True)
    mock_resp = MagicMock(status_code=200)
    mock_resp.text = (
        '<a href="/thredds/fileServer/osf/currents2/RSMC_hycom_20261210.nc">HYCOM</a>'
        '<a href="/thredds/fileServer/osf/ww3/rsmc_combined_ww3_20261209.nc">WW3</a>'
    )

    with patch("connectors.incois.requests.get", return_value=mock_resp) as mock_get:
        hycom_url, ww3_url = provider._discover_active_urls()

    mock_get.assert_called_once()
    assert mock_get.call_args.kwargs["verify"] is True
    assert mock_get.call_args.kwargs["timeout"] == 17
    assert hycom_url == "https://www.incois.gov.in/thredds/dodsC/osf/currents2/RSMC_hycom_20261210.nc"
    assert ww3_url == "https://www.incois.gov.in/thredds/dodsC/osf/ww3/rsmc_combined_ww3_20261209.nc"


def test_incois_cf_time_selection_and_safe_float():
    """Verify netCDF4.num2date selects the nearest forecast step independently for HYCOM and WW3."""
    class MockTimeVar:
        def __init__(self, values, units, calendar="standard"):
            self._values = np.array(values, dtype=float)
            self.units = units
            self.calendar = calendar

        def __getitem__(self, item):
            return self._values[item]

    target = datetime(2026, 12, 10, 13, 0, tzinfo=timezone.utc)

    # HYCOM: days since 1900-12-31 (06:00 yesterday, 00:00 today, 12:00 today, 18:00 today)
    hycom_var = MockTimeVar([45999.25, 46000.0, 46000.5, 46000.75], "days since 1900-12-31")
    h_idx, h_iso = INCOISProvider._select_nearest_time_index(hycom_var, target)
    assert h_idx == 2
    assert h_iso == "2026-12-10T12:00:00+00:00"

    # WW3: hours since 0001-01-01 00:00:00 (00:00, 06:00, 12:00, 15:00 today)
    ww3_var = MockTimeVar([17759064.0, 17759070.0, 17759076.0, 17759079.0], "hours since 0001-01-01 00:00:00")
    w_idx, w_iso = INCOISProvider._select_nearest_time_index(ww3_var, target)
    assert w_idx == 2
    assert w_iso == "2026-12-10T12:00:00+00:00"

    # Even at 13:45Z (closer to future 15:00Z than 12:00Z), prefer latest valid step <= target_time
    target_late = datetime(2026, 12, 10, 13, 45, tzinfo=timezone.utc)
    w_idx_late, w_iso_late = INCOISProvider._select_nearest_time_index(ww3_var, target_late)
    assert w_idx_late == 2
    assert w_iso_late == "2026-12-10T12:00:00+00:00"

    # Masked / NaN / Inf safety
    assert _safe_float(np.ma.masked) is None
    assert _safe_float(float("nan")) is None
    assert _safe_float(float("inf")) is None
    assert _safe_float(1.25) == 1.25


def test_incois_upstream_failure_vs_masked_land_no_data():
    """Verify upstream NetCDF outages return UNAVAILABLE while masked land points return NO_DATA."""
    provider = INCOISProvider(enabled=True)

    # 1. Both upstream datasets fail to open -> UNAVAILABLE (not NO_DATA)
    with patch.object(
        provider,
        "_discover_active_urls",
        return_value=("https://example.test/hycom.nc", "https://example.test/ww3.nc"),
    ), patch("netCDF4.Dataset", side_effect=OSError("OPeNDAP server unreachable")):
        err_res = provider.fetch_marine_data(latitude=17.6868, longitude=83.2185)

    assert err_res.status == ProviderStatus.UNAVAILABLE
    assert err_res.records == []

    # 2. Datasets open cleanly but requested point contains only masked / NaN values -> NO_DATA
    class MockMaskedDataset:
        def __init__(self, is_hycom: bool):
            masked_2d = np.ma.masked_all((2, 2))
            if is_hycom:
                self.variables = {
                    "LAT": np.array([17.5, 17.8]),
                    "LON": np.array([83.1, 83.4]),
                    "TIME": MagicMock(__getitem__=lambda self, i: np.array([46000.5]), units="days since 1900-12-31", calendar="standard"),
                    "UVEL": np.ma.masked_all((1, 1, 2, 2)),
                    "VVEL": np.ma.masked_all((1, 1, 2, 2)),
                    "TEMP": np.ma.masked_all((1, 1, 2, 2)),
                }
            else:
                self.variables = {
                    "IOYAXIS": np.array([17.5, 17.8]),
                    "IOXAXIS": np.array([83.1, 83.4]),
                    "TIME": MagicMock(__getitem__=lambda self, i: np.array([17759076.0]), units="hours since 0001-01-01 00:00:00", calendar="standard"),
                    "HS": np.ma.masked_all((1, 2, 2)),
                    "MWD": np.ma.masked_all((1, 2, 2)),
                    "PWP": np.ma.masked_all((1, 2, 2)),
                    "PHS00": np.ma.masked_all((1, 2, 2)),
                    "PTP00": np.ma.masked_all((1, 2, 2)),
                    "PDI00": np.ma.masked_all((1, 2, 2)),
                }
            self._masked_2d = masked_2d

        def close(self):
            pass

    def _mock_open(url):
        return MockMaskedDataset("hycom" in url)

    with patch.object(
        provider,
        "_discover_active_urls",
        return_value=("https://example.test/hycom.nc", "https://example.test/ww3.nc"),
    ), patch("netCDF4.Dataset", side_effect=_mock_open):
        land_res = provider.fetch_marine_data(latitude=17.6868, longitude=83.2185)

    assert land_res.status == ProviderStatus.NO_DATA
    assert land_res.records == []


def test_multi_provider_persistence_preserves_source_provenance():
    """Verify MarineDataService._persist_records groups MarineObservation rows by actual source."""
    db = SessionLocal()
    lat, lon = 19.2250, 84.9750
    now = datetime.now(timezone.utc)
    now_iso = now.isoformat()

    existing_ids = {
        row_id
        for (row_id,) in db.query(MarineObservation.id)
        .filter(MarineObservation.latitude == lat, MarineObservation.longitude == lon)
        .all()
    }
    created_ids = []
    try:
        service = MarineDataService()
        mixed_records = [
            NormalizedMarineRecord(
                parameter="ocean_current_velocity",
                value=1.2,
                unit="km/h",
                latitude=lat,
                longitude=lon,
                valid_time=now_iso,
                retrieved_at=now_iso,
                source="INCOIS",
                data_type=MarineDataType.MODEL,
                freshness_status=DataFreshnessStatus.FRESH,
                quality_status=DataQualityStatus.VALIDATED,
            ),
            NormalizedMarineRecord(
                parameter="wave_height",
                value=1.65,
                unit="m",
                latitude=lat,
                longitude=lon,
                valid_time=now_iso,
                retrieved_at=now_iso,
                source="Fallback (Open-Meteo / GFS)",
                data_type=MarineDataType.MODEL,
                freshness_status=DataFreshnessStatus.FRESH,
                quality_status=DataQualityStatus.VALIDATED,
            ),
        ]

        service._persist_records(db=db, latitude=lat, longitude=lon, records=mixed_records, current_time=now)

        rows = (
            db.query(MarineObservation)
            .filter(MarineObservation.latitude == lat, MarineObservation.longitude == lon)
            .all()
        )
        new_rows = [r for r in rows if r.id not in existing_ids]
        created_ids = [r.id for r in new_rows]

        rows_by_source = {r.source: r for r in new_rows}
        assert "INCOIS" in rows_by_source
        assert "Fallback (Open-Meteo / GFS)" in rows_by_source

        incois_row = rows_by_source["INCOIS"]
        fallback_row = rows_by_source["Fallback (Open-Meteo / GFS)"]
        assert incois_row.ocean_current_velocity_kmh == 1.2
        assert incois_row.wave_height_m is None
        assert fallback_row.wave_height_m == 1.65
        assert fallback_row.ocean_current_velocity_kmh is None
    finally:
        if created_ids:
            db.query(MarineObservation).filter(MarineObservation.id.in_(created_ids)).delete(synchronize_session=False)
            db.commit()
        db.close()


if __name__ == "__main__":
    test_incois_persistence()
    print("INCOIS persistence test completed successfully.")
