import os
import math
import logging
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional
import requests
from dotenv import load_dotenv

from connectors.base import BaseMarineDataProvider
from schemas.marine_provider import (
    DataFreshnessStatus,
    DataQualityStatus,
    MarineDataType,
    NormalizedMarineRecord,
    ProviderResponse,
    ProviderStatus,
)

logger = logging.getLogger(__name__)

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(BACKEND_DIR, ".env"), override=False)


def _first_non_empty(*values: Optional[str]) -> Optional[str]:
    for value in values:
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _normalize_utc_timestamp(raw_time: Any, fallback_iso: str) -> str:
    """Normalize a Copernicus timestamp to UTC ISO 8601 format."""
    if raw_time is None:
        return fallback_iso

    # Handle pandas Timestamp / datetime instances directly
    if hasattr(raw_time, "to_pydatetime"):
        try:
            raw_time = raw_time.to_pydatetime()
        except Exception:
            pass

    if isinstance(raw_time, datetime):
        if raw_time.tzinfo is None:
            return raw_time.replace(tzinfo=timezone.utc).isoformat()
        return raw_time.astimezone(timezone.utc).isoformat()

    raw_str = str(raw_time).strip()
    if not raw_str or raw_str.lower() in ("nat", "none", "nan"):
        return fallback_iso

    try:
        parsed = datetime.fromisoformat(raw_str.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        else:
            parsed = parsed.astimezone(timezone.utc)
        return parsed.isoformat()
    except ValueError:
        return fallback_iso


class CopernicusProvider(BaseMarineDataProvider):
    """
    Provider connector for Copernicus Marine Environment Monitoring Service (CMEMS)
    and European Space Agency (ESA) Sentinel Satellite missions.
    
    Supports:
    - CMEMS Global Ocean Physics Analysis and Forecast: Sea Surface Current (uo, vo),
      Sea Surface Temperature (SST), Salinity, Sea Surface Height.
    - Sentinel-3 SLSTR & OLCI: Bio-optical and thermal measurements.
    
    Uses official `copernicusmarine` Python client when username/password credentials
    are provided in configuration, with fallback to REST API endpoints.
    """

    DATASET_CURRENTS = "cmems_mod_glo_phy-cur_anfc_0.083deg_P1D-m"

    def __init__(
        self,
        api_key: Optional[str] = None,
        username: Optional[str] = None,
        password: Optional[str] = None,
        base_url: Optional[str] = None,
        timeout_seconds: int = 20,
        enabled: Optional[bool] = None,
    ):
        self.api_key = (
            _first_non_empty(api_key)
            if api_key is not None
            else _first_non_empty(os.getenv("COPERNICUS_API_KEY"))
        )
        self.username = (
            _first_non_empty(username)
            if username is not None
            else _first_non_empty(
                os.getenv("COPERNICUS_USERNAME"),
                os.getenv("COPERNICUSMARINE_SERVICE_USERNAME"),
            )
        )
        self.password = (
            _first_non_empty(password)
            if password is not None
            else _first_non_empty(
                os.getenv("COPERNICUS_PASSWORD"),
                os.getenv("COPERNICUSMARINE_SERVICE_PASSWORD"),
            )
        )
        self.base_url = (
            base_url
            if base_url is not None
            else os.getenv("COPERNICUS_BASE_URL", "https://marine.copernicus.eu/api")
        ).strip()
        self.timeout = timeout_seconds
        if enabled is None:
            self.enabled = os.getenv("COPERNICUS_ENABLED", "true").strip().lower() in (
                "true",
                "1",
                "yes",
            )
        else:
            self.enabled = bool(enabled)

    @property
    def provider_name(self) -> str:
        return "Copernicus Marine"

    @property
    def provider_category(self) -> str:
        return "SATELLITE_EO_AND_BIO_OPTICS"

    @property
    def governing_authority(self) -> str:
        return "Copernicus Marine Service / European Space Agency (ESA)"

    @property
    def is_configured(self) -> bool:
        """
        Returns True if Copernicus is enabled and credentials (username+password
        or API key) are present.
        """
        if not self.enabled:
            return False
        has_token = bool(self.api_key)
        has_userpass = bool(self.username and self.password)
        return has_token or has_userpass

    def fetch(self, **kwargs: Any) -> Dict[str, Any]:
        """Legacy BaseDataConnector fetch implementation."""
        lat = kwargs.get("latitude", 0.0)
        lon = kwargs.get("longitude", 0.0)
        res = self.fetch_marine_data(latitude=lat, longitude=lon)
        if res.status != ProviderStatus.HEALTHY and res.status != ProviderStatus.NO_DATA:
            raise requests.RequestException(res.error_message or f"Copernicus error: {res.status}")
        return res.raw_response or {}

    def normalize(self, raw_data: Any) -> Dict[str, Any]:
        """Legacy BaseDataConnector normalize implementation."""
        return {
            "source": self.provider_name,
            "retrieved_at": datetime.now(timezone.utc).isoformat(),
            "data_type": "OBSERVATION_ASSIMILATION",
            "quality_flag": "OPERATIONAL_QUALITY",
            "measurements": raw_data.get("measurements", {}),
        }

    def fetch_marine_data(
        self,
        latitude: float,
        longitude: float,
        variables: Optional[List[str]] = None,
        start_time: Optional[datetime] = None,
        end_time: Optional[datetime] = None,
        location_context: Optional[Dict[str, Any]] = None,
    ) -> ProviderResponse:
        """
        Queries Copernicus Marine Service for ocean dynamics and bio-optical data.
        Attempts official copernicusmarine toolbox extraction first when credentials exist.
        """
        now = datetime.now(timezone.utc)
        now_iso = now.isoformat()

        # Step 1: Check enabled flag and configuration
        if not self.enabled:
            logger.info("Copernicus Marine provider is disabled via COPERNICUS_ENABLED.")
            return ProviderResponse(
                provider_name=self.provider_name,
                status=ProviderStatus.CONFIGURATION_REQUIRED,
                error_message="Copernicus Marine provider is disabled in configuration (COPERNICUS_ENABLED=false).",
                records=[],
                retrieved_at=now_iso,
            )

        if not self.is_configured:
            logger.info("Copernicus provider is not configured with live API credentials.")
            return ProviderResponse(
                provider_name=self.provider_name,
                status=ProviderStatus.CONFIGURATION_REQUIRED,
                error_message="Copernicus Marine access requires institutional credentials (COPERNICUS_USERNAME / COPERNICUS_PASSWORD or COPERNICUS_API_KEY).",
                records=[],
                retrieved_at=now_iso,
            )

        # Step 2: Try official copernicusmarine Python Toolbox
        if self.username and self.password:
            try:
                import copernicusmarine  # noqa: F401
                return self._fetch_via_toolbox(
                    latitude=latitude,
                    longitude=longitude,
                    variables=variables or ["uo", "vo"],
                    now=now,
                )
            except ImportError:
                logger.debug("copernicusmarine package not installed, falling back to configured Copernicus REST endpoint.")
            except Exception as e:
                logger.warning("Copernicus Toolbox query encountered error: %s", type(e).__name__)
                if self._is_auth_error(e):
                    return ProviderResponse(
                        provider_name=self.provider_name,
                        status=ProviderStatus.AUTH_FAILURE,
                        error_message="Copernicus Marine authentication failed. Please check credentials.",
                        records=[],
                        retrieved_at=now_iso,
                    )
                return ProviderResponse(
                    provider_name=self.provider_name,
                    status=ProviderStatus.UNAVAILABLE,
                    error_message=f"Copernicus Marine toolbox query failed: {type(e).__name__}",
                    records=[],
                    retrieved_at=now_iso,
                )

        # Step 3: Configured Copernicus REST API endpoint (no third-party or synthetic fallback)
        return self._fetch_via_rest(latitude=latitude, longitude=longitude, now_iso=now_iso)

    @staticmethod
    def _is_auth_error(exc: Exception) -> bool:
        name = type(exc).__name__.lower()
        msg = str(exc).lower()
        auth_markers = (
            "credential",
            "password",
            "username",
            "unauthorized",
            "unauthenticated",
            "authentication",
            "invalid_grant",
            "401",
            "403",
        )
        return any(marker in name or marker in msg for marker in auth_markers)

    def _fetch_via_toolbox(
        self,
        latitude: float,
        longitude: float,
        variables: List[str],
        now: datetime,
    ) -> ProviderResponse:
        """
        Retrieves real-time ocean current data using official copernicusmarine Python package
        with direct username/password authentication.
        """
        import copernicusmarine

        now_iso = now.isoformat()

        # Query a small bounding box around requested point
        delta = 0.15
        min_lon = round(longitude - delta, 4)
        max_lon = round(longitude + delta, 4)
        min_lat = round(latitude - delta, 4)
        max_lat = round(latitude + delta, 4)

        start_date = (now - timedelta(days=2)).strftime("%Y-%m-%d")
        end_date = now.strftime("%Y-%m-%d")

        try:
            df = copernicusmarine.read_dataframe(
                dataset_id=self.DATASET_CURRENTS,
                username=self.username,
                password=self.password,
                variables=variables,
                minimum_longitude=min_lon,
                maximum_longitude=max_lon,
                minimum_latitude=min_lat,
                maximum_latitude=max_lat,
                start_datetime=start_date,
                end_datetime=end_date,
                minimum_depth=0.5,
                maximum_depth=1.0,
            )

            if df is None or df.empty:
                return ProviderResponse(
                    provider_name=self.provider_name,
                    status=ProviderStatus.NO_DATA,
                    error_message=f"No Copernicus grid cell or observation available for ({latitude}, {longitude}).",
                    records=[],
                    retrieved_at=now_iso,
                )

            # Get the latest timestamp row closest to the requested lat/lon
            df_reset = df.reset_index()
            # Sort by time descending
            if "time" in df_reset.columns:
                df_reset = df_reset.sort_values(by="time", ascending=False)

            # Find closest row by Euclidean distance
            df_reset["dist"] = (df_reset["latitude"] - latitude)**2 + (df_reset["longitude"] - longitude)**2
            closest = df_reset.sort_values(by=["dist"]).iloc[0]

            obs_lat = float(closest["latitude"])
            obs_lon = float(closest["longitude"])
            obs_time = _normalize_utc_timestamp(
                closest["time"] if "time" in closest else None,
                fallback_iso=now_iso,
            )
            
            records: List[NormalizedMarineRecord] = []
            
            uo_val = float(closest["uo"]) if "uo" in closest and not math.isnan(closest["uo"]) else None
            vo_val = float(closest["vo"]) if "vo" in closest and not math.isnan(closest["vo"]) else None

            if uo_val is not None:
                records.append(
                    NormalizedMarineRecord(
                        parameter="ocean_current_u",
                        value=round(uo_val, 4),
                        unit="m/s",
                        latitude=obs_lat,
                        longitude=obs_lon,
                        valid_time=obs_time,
                        retrieved_at=now_iso,
                        source=self.provider_name,
                        data_type=MarineDataType.MODEL,
                        freshness_status=DataFreshnessStatus.FRESH,
                        quality_status=DataQualityStatus.VALIDATED,
                        confidence=0.92,
                        raw_identifier=self.DATASET_CURRENTS,
                        metadata={"variable": "uo", "depth_m": 0.494},
                    )
                )

            if vo_val is not None:
                records.append(
                    NormalizedMarineRecord(
                        parameter="ocean_current_v",
                        value=round(vo_val, 4),
                        unit="m/s",
                        latitude=obs_lat,
                        longitude=obs_lon,
                        valid_time=obs_time,
                        retrieved_at=now_iso,
                        source=self.provider_name,
                        data_type=MarineDataType.MODEL,
                        freshness_status=DataFreshnessStatus.FRESH,
                        quality_status=DataQualityStatus.VALIDATED,
                        confidence=0.92,
                        raw_identifier=self.DATASET_CURRENTS,
                        metadata={"variable": "vo", "depth_m": 0.494},
                    )
                )

            if uo_val is not None and vo_val is not None:
                # Calculate speed and direction
                speed_ms = math.sqrt(uo_val**2 + vo_val**2)
                speed_kmh = round(speed_ms * 3.6, 2)
                # Direction to which current flows (oceanographic convention)
                direction_deg = round((math.atan2(uo_val, vo_val) * 180.0 / math.pi + 360.0) % 360.0, 1)

                records.append(
                    NormalizedMarineRecord(
                        parameter="ocean_current_velocity",
                        value=speed_kmh,
                        unit="km/h",
                        latitude=obs_lat,
                        longitude=obs_lon,
                        valid_time=obs_time,
                        retrieved_at=now_iso,
                        source=self.provider_name,
                        data_type=MarineDataType.MODEL,
                        freshness_status=DataFreshnessStatus.FRESH,
                        quality_status=DataQualityStatus.VALIDATED,
                        confidence=0.92,
                        raw_identifier=self.DATASET_CURRENTS,
                        metadata={"speed_ms": round(speed_ms, 3), "depth_m": 0.494},
                    )
                )

                records.append(
                    NormalizedMarineRecord(
                        parameter="ocean_current_direction",
                        value=direction_deg,
                        unit="deg",
                        latitude=obs_lat,
                        longitude=obs_lon,
                        valid_time=obs_time,
                        retrieved_at=now_iso,
                        source=self.provider_name,
                        data_type=MarineDataType.MODEL,
                        freshness_status=DataFreshnessStatus.FRESH,
                        quality_status=DataQualityStatus.VALIDATED,
                        confidence=0.92,
                        raw_identifier=self.DATASET_CURRENTS,
                        metadata={"depth_m": 0.494},
                    )
                )

            raw_summary = {
                "dataset_id": self.DATASET_CURRENTS,
                "grid_lat": obs_lat,
                "grid_lon": obs_lon,
                "uo": uo_val,
                "vo": vo_val,
                "time": obs_time,
                "samples_count": len(df_reset),
            }

            return ProviderResponse(
                provider_name=self.provider_name,
                status=ProviderStatus.HEALTHY,
                records=records,
                raw_response=raw_summary,
                retrieved_at=now_iso,
            )

        except Exception as e:
            if self._is_auth_error(e):
                logger.warning("Copernicus Marine authentication failed: %s", type(e).__name__)
                return ProviderResponse(
                    provider_name=self.provider_name,
                    status=ProviderStatus.AUTH_FAILURE,
                    error_message="Copernicus Marine authentication failed. Verify COPERNICUS_USERNAME and COPERNICUS_PASSWORD.",
                    records=[],
                    retrieved_at=now_iso,
                )
            if isinstance(e, (TimeoutError, requests.Timeout)) or "timeout" in type(e).__name__.lower() or "timeout" in str(e).lower():
                logger.warning("Copernicus Marine toolbox request timed out.")
                return ProviderResponse(
                    provider_name=self.provider_name,
                    status=ProviderStatus.TIMEOUT,
                    error_message="Copernicus Marine upstream request timed out.",
                    records=[],
                    retrieved_at=now_iso,
                )
            if "outofbounds" in type(e).__name__.lower() or "out of bounds" in str(e).lower():
                return ProviderResponse(
                    provider_name=self.provider_name,
                    status=ProviderStatus.NO_DATA,
                    error_message=f"No Copernicus grid cell or observation available for ({latitude}, {longitude}).",
                    records=[],
                    retrieved_at=now_iso,
                )
            logger.error("Copernicus data extraction error: %s", type(e).__name__, exc_info=True)
            return ProviderResponse(
                provider_name=self.provider_name,
                status=ProviderStatus.UNAVAILABLE,
                error_message=f"Copernicus data query failed: {type(e).__name__}",
                records=[],
                retrieved_at=now_iso,
            )

    def _fetch_via_rest(
        self,
        latitude: float,
        longitude: float,
        now_iso: str,
    ) -> ProviderResponse:
        """Configured Copernicus REST API point extract with strict provenance (no synthetic/third-party fallback)."""
        endpoint = f"{self.base_url.rstrip('/')}/v1/point-extract"
        headers = {
            "Accept": "application/json",
            "User-Agent": "OCEANIS-Intelligence-Platform/1.0",
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        params = {
            "latitude": latitude,
            "longitude": longitude,
        }

        try:
            auth = (self.username, self.password) if (self.username and self.password and not self.api_key) else None
            resp = requests.get(endpoint, headers=headers, auth=auth, params=params, timeout=self.timeout)

            if resp.status_code in (401, 403):
                return ProviderResponse(
                    provider_name=self.provider_name,
                    status=ProviderStatus.AUTH_FAILURE,
                    error_message=f"Copernicus Marine REST endpoint returned HTTP {resp.status_code}. Verify credentials and access permissions.",
                    records=[],
                    retrieved_at=now_iso,
                )

            if resp.status_code in (204, 404):
                return ProviderResponse(
                    provider_name=self.provider_name,
                    status=ProviderStatus.NO_DATA,
                    error_message=f"Copernicus Marine REST endpoint returned HTTP {resp.status_code} for ({latitude}, {longitude}).",
                    records=[],
                    retrieved_at=now_iso,
                )

            resp.raise_for_status()

            try:
                payload = resp.json()
            except ValueError:
                return ProviderResponse(
                    provider_name=self.provider_name,
                    status=ProviderStatus.INVALID_RESPONSE,
                    error_message="Copernicus Marine REST endpoint returned invalid JSON.",
                    records=[],
                    retrieved_at=now_iso,
                )

            if not isinstance(payload, dict):
                return ProviderResponse(
                    provider_name=self.provider_name,
                    status=ProviderStatus.INVALID_RESPONSE,
                    error_message="Copernicus Marine REST response is not a JSON object.",
                    records=[],
                    retrieved_at=now_iso,
                )

            records = self._parse_copernicus_payload(payload, latitude, longitude, now_iso)
            if not records:
                return ProviderResponse(
                    provider_name=self.provider_name,
                    status=ProviderStatus.NO_DATA,
                    error_message=f"No Copernicus Marine observations found in response for ({latitude}, {longitude}).",
                    records=[],
                    raw_response=payload,
                    retrieved_at=now_iso,
                )

            return ProviderResponse(
                provider_name=self.provider_name,
                status=ProviderStatus.HEALTHY,
                records=records,
                raw_response=payload,
                retrieved_at=now_iso,
            )

        except requests.Timeout:
            logger.warning("Copernicus Marine REST request timed out.")
            return ProviderResponse(
                provider_name=self.provider_name,
                status=ProviderStatus.TIMEOUT,
                error_message="Copernicus Marine REST request timed out.",
                records=[],
                retrieved_at=now_iso,
            )
        except requests.HTTPError as exc:
            status_code = exc.response.status_code if exc.response is not None else None
            logger.warning("Copernicus Marine REST HTTP error: %s", status_code)
            return ProviderResponse(
                provider_name=self.provider_name,
                status=ProviderStatus.UNAVAILABLE,
                error_message=f"Copernicus Marine REST endpoint returned HTTP error: {status_code}",
                records=[],
                retrieved_at=now_iso,
            )
        except requests.RequestException as exc:
            logger.warning("Copernicus Marine REST network failure: %s", type(exc).__name__)
            return ProviderResponse(
                provider_name=self.provider_name,
                status=ProviderStatus.UNAVAILABLE,
                error_message=f"Copernicus Marine REST request failed: {type(exc).__name__}",
                records=[],
                retrieved_at=now_iso,
            )

    def _parse_copernicus_payload(
        self,
        payload: Dict[str, Any],
        latitude: float,
        longitude: float,
        retrieved_at: str,
    ) -> List[NormalizedMarineRecord]:
        records: List[NormalizedMarineRecord] = []
        data = payload.get("data", payload)
        valid_time = _normalize_utc_timestamp(
            payload.get("valid_time") or payload.get("timestamp"),
            fallback_iso=retrieved_at,
        )

        mappings = {
            "sea_surface_temperature": ("sea_surface_temperature", "C", MarineDataType.MODEL),
            "sst": ("sea_surface_temperature", "C", MarineDataType.MODEL),
            "chlorophyll_a": ("chlorophyll_a", "mg/m3", MarineDataType.MODEL),
            "chl": ("chlorophyll_a", "mg/m3", MarineDataType.MODEL),
            "salinity": ("salinity", "PSU", MarineDataType.MODEL),
            "sea_surface_salinity": ("salinity", "PSU", MarineDataType.MODEL),
            "sea_level_anomaly": ("sea_level_anomaly", "m", MarineDataType.MODEL),
            "current_velocity_u": ("ocean_current_u", "m/s", MarineDataType.MODEL),
            "current_velocity_v": ("ocean_current_v", "m/s", MarineDataType.MODEL),
        }

        for field, (param_name, unit, dtype) in mappings.items():
            if field in data and data[field] is not None:
                val = data[field]
                try:
                    num_val = float(val)
                    records.append(
                        NormalizedMarineRecord(
                            parameter=param_name,
                            value=num_val,
                            unit=unit,
                            latitude=latitude,
                            longitude=longitude,
                            valid_time=valid_time,
                            retrieved_at=retrieved_at,
                            source=self.provider_name,
                            data_type=dtype,
                            freshness_status=DataFreshnessStatus.FRESH,
                            quality_status=DataQualityStatus.VALIDATED,
                            confidence=0.88,
                            raw_identifier=payload.get("product_id") or "CMEMS_GLOBAL_ANALYSIS_FORECAST",
                        )
                    )
                except (ValueError, TypeError):
                    continue

        return records
