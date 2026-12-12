import os
import math
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
import numpy as np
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


def _parse_bool_env(raw: Optional[str], default: bool = True) -> bool:
    if raw is None:
        return default
    cleaned = raw.strip().lower()
    if not cleaned:
        return default
    if cleaned in ("true", "1", "yes"):
        return True
    if cleaned in ("false", "0", "no"):
        return False
    return default


def _safe_float(value: Any) -> Optional[float]:
    """Convert a value to finite float, rejecting None, bool, masked, non-numeric, NaN, and Inf."""
    if value is None or isinstance(value, bool) or np.ma.is_masked(value):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(num) or math.isinf(num):
        return None
    return num


def _normalize_utc_iso(raw_time: Any, fallback_iso: str) -> str:
    """Normalize an Open-Meteo timestamp to UTC ISO 8601 with +00:00."""
    if raw_time is None:
        return fallback_iso
    if isinstance(raw_time, datetime):
        if raw_time.tzinfo is None:
            return raw_time.replace(tzinfo=timezone.utc).isoformat()
        return raw_time.astimezone(timezone.utc).isoformat()
    raw_str = str(raw_time).strip()
    if not raw_str:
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


class FallbackMarineProvider(BaseMarineDataProvider):
    """
    High-availability worldwide fallback marine data provider.
    
    Wraps Open-Meteo Marine API (assimilating NOAA GFS Wave, ECMWF WAM, and Copernicus Marine models)
    and Open-Meteo Atmospheric Forecast API.
    
    Guarantees:
    - Configured via FALLBACK_ENABLED, FALLBACK_MARINE_API_URL, and FALLBACK_WEATHER_API_URL
      with safe defaults (no mandatory API key).
    - Strict coordinate-based fetching for any global ocean location.
    - Zero fake data: If coordinates return nulls or are inland, returns ProviderStatus.NO_DATA.
    """

    MARINE_URL = "http://marine-api.open-meteo.com/v1/marine"
    WEATHER_URL = "https://api.open-meteo.com/v1/forecast"

    def __init__(
        self,
        timeout_seconds: int = 15,
        enabled: Optional[bool] = None,
        marine_url: Optional[str] = None,
        weather_url: Optional[str] = None,
        max_retries: int = 1,
    ):
        self.timeout = timeout_seconds
        self.max_retries = max(0, int(max_retries))
        if enabled is None:
            self.enabled = _parse_bool_env(os.getenv("FALLBACK_ENABLED"), default=True)
        else:
            self.enabled = bool(enabled)

        self.marine_url = (
            _first_non_empty(marine_url)
            if marine_url is not None
            else _first_non_empty(os.getenv("FALLBACK_MARINE_API_URL"))
        ) or self.MARINE_URL
        self.weather_url = (
            _first_non_empty(weather_url)
            if weather_url is not None
            else _first_non_empty(os.getenv("FALLBACK_WEATHER_API_URL"))
        ) or self.WEATHER_URL
        self._session = requests.Session()

    @property
    def provider_name(self) -> str:
        return "Fallback (Open-Meteo / GFS)"

    @property
    def provider_category(self) -> str:
        return "FALLBACK_GLOBAL_MODEL"

    @property
    def governing_authority(self) -> str:
        return "Open-Meteo / NOAA / ECMWF / DWD Assimilation"

    @property
    def is_configured(self) -> bool:
        return bool(self.enabled and self.marine_url and self.weather_url)

    def fetch(self, **kwargs: Any) -> Dict[str, Any]:
        """Legacy BaseDataConnector fetch implementation."""
        lat = kwargs.get("latitude", 0.0)
        lon = kwargs.get("longitude", 0.0)
        res = self.fetch_marine_data(latitude=lat, longitude=lon)
        if res.status != ProviderStatus.HEALTHY and res.status != ProviderStatus.NO_DATA:
            raise requests.RequestException(res.error_message or f"Fallback error: {res.status}")
        return res.raw_response or {}

    def normalize(self, raw_data: Any) -> Dict[str, Any]:
        """Legacy BaseDataConnector normalize implementation."""
        return {
            "source": self.provider_name,
            "retrieved_at": datetime.now(timezone.utc).isoformat(),
            "data_type": "MODEL",
            "quality_flag": "OPERATIONAL_MODEL",
            "conditions": raw_data.get("conditions", {}),
        }

    def _request_endpoint(
        self,
        url: str,
        params: Dict[str, Any],
    ) -> Tuple[Optional[Dict[str, Any]], ProviderStatus, Optional[str]]:
        """
        Execute a bounded GET request against an Open-Meteo endpoint with one retry
        on transient ConnectionError, Timeout, HTTP 5xx, and HTTP 429.
        """
        last_status = ProviderStatus.UNAVAILABLE
        last_error: Optional[str] = None

        for attempt in range(self.max_retries + 1):
            try:
                resp = self._session.get(url, params=params, timeout=self.timeout)
            except requests.Timeout:
                last_status = ProviderStatus.TIMEOUT
                last_error = "Fallback upstream endpoint timed out."
                if attempt < self.max_retries:
                    continue
                return None, last_status, last_error
            except requests.ConnectionError as exc:
                last_status = ProviderStatus.UNAVAILABLE
                last_error = f"Fallback connection error: {type(exc).__name__}"
                if attempt < self.max_retries:
                    continue
                return None, last_status, last_error
            except requests.RequestException as exc:
                return None, ProviderStatus.UNAVAILABLE, f"Fallback request error: {type(exc).__name__}"

            status_code = resp.status_code
            if status_code == 200:
                try:
                    payload = resp.json()
                except ValueError:
                    return None, ProviderStatus.INVALID_RESPONSE, "Fallback endpoint returned invalid JSON."
                if not isinstance(payload, dict):
                    return None, ProviderStatus.INVALID_RESPONSE, "Fallback endpoint response is not a JSON object."
                return payload, ProviderStatus.HEALTHY, None

            if status_code in (204, 400, 404):
                return None, ProviderStatus.NO_DATA, f"Fallback endpoint returned HTTP {status_code}."

            if status_code in (401, 403):
                return None, ProviderStatus.AUTH_FAILURE, f"Fallback endpoint returned HTTP {status_code}."

            if status_code == 429 or 500 <= status_code < 600:
                last_status = ProviderStatus.UNAVAILABLE
                last_error = f"Fallback endpoint returned HTTP {status_code}."
                if attempt < self.max_retries:
                    continue
                return None, last_status, last_error

            return None, ProviderStatus.UNAVAILABLE, f"Fallback endpoint returned HTTP {status_code}."

        return None, last_status, last_error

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
        Retrieves real numerical ocean physics and surface atmospheric metrics.
        """
        now = datetime.now(timezone.utc)
        now_iso = now.isoformat()

        if not self.enabled:
            logger.info("Fallback provider is disabled via FALLBACK_ENABLED.")
            return ProviderResponse(
                provider_name=self.provider_name,
                status=ProviderStatus.CONFIGURATION_REQUIRED,
                error_message="Fallback marine provider is disabled in configuration (FALLBACK_ENABLED=false).",
                records=[],
                retrieved_at=now_iso,
            )

        lat_val = _safe_float(latitude)
        lon_val = _safe_float(longitude)
        if lat_val is None or lon_val is None or not (-90.0 <= lat_val <= 90.0) or not (-180.0 <= lon_val <= 180.0):
            return ProviderResponse(
                provider_name=self.provider_name,
                status=ProviderStatus.INVALID_REQUEST,
                error_message=f"Invalid coordinates for fallback query: latitude={latitude}, longitude={longitude}.",
                records=[],
                retrieved_at=now_iso,
            )

        marine_params = {
            "latitude": lat_val,
            "longitude": lon_val,
            "forecast_days": 1,
            "current": (
                "wave_height,"
                "wave_direction,"
                "wave_period,"
                "wind_wave_height,"
                "wind_wave_direction,"
                "wind_wave_period,"
                "swell_wave_height,"
                "swell_wave_direction,"
                "swell_wave_period,"
                "ocean_current_velocity,"
                "ocean_current_direction,"
                "sea_surface_temperature"
            ),
            "timezone": "UTC",
        }

        weather_params = {
            "latitude": lat_val,
            "longitude": lon_val,
            "forecast_days": 1,
            "current": (
                "temperature_2m,"
                "relative_humidity_2m,"
                "wind_speed_10m,"
                "wind_direction_10m,"
                "precipitation,"
                "surface_pressure"
            ),
            "timezone": "UTC",
        }

        # Execute Marine and Weather requests independently so one failure does not discard the other
        marine_json, marine_status, marine_err = self._request_endpoint(self.marine_url, marine_params)
        weather_json, weather_status, weather_err = self._request_endpoint(self.weather_url, weather_params)

        raw_payload: Dict[str, Any] = {}
        if marine_json is not None:
            raw_payload["marine"] = marine_json
        if weather_json is not None:
            raw_payload["weather"] = weather_json

        records = self._parse_fallback_payload(
            marine_json or {},
            weather_json or {},
            lat_val,
            lon_val,
            now_iso,
        )

        if records:
            return ProviderResponse(
                provider_name=self.provider_name,
                status=ProviderStatus.HEALTHY,
                records=records,
                raw_response=raw_payload,
                retrieved_at=now_iso,
            )

        # Classify total failure accurately when zero usable records were produced
        statuses = (marine_status, weather_status)
        errors = [e for e in (marine_err, weather_err) if e]
        error_detail = "; ".join(errors) if errors else "Fallback provider returned no usable values."

        if marine_status == ProviderStatus.TIMEOUT and weather_status == ProviderStatus.TIMEOUT:
            logger.warning("Fallback marine and weather endpoints timed out for (%s, %s)", lat_val, lon_val)
            return ProviderResponse(
                provider_name=self.provider_name,
                status=ProviderStatus.TIMEOUT,
                error_message="Fallback marine and weather servers timed out.",
                records=[],
                retrieved_at=now_iso,
            )

        if ProviderStatus.INVALID_RESPONSE in statuses:
            return ProviderResponse(
                provider_name=self.provider_name,
                status=ProviderStatus.INVALID_RESPONSE,
                error_message=error_detail,
                records=[],
                raw_response=raw_payload or None,
                retrieved_at=now_iso,
            )

        if ProviderStatus.UNAVAILABLE in statuses or ProviderStatus.TIMEOUT in statuses:
            logger.warning("Fallback provider unavailable for (%s, %s): %s", lat_val, lon_val, error_detail)
            return ProviderResponse(
                provider_name=self.provider_name,
                status=ProviderStatus.UNAVAILABLE,
                error_message=error_detail,
                records=[],
                raw_response=raw_payload or None,
                retrieved_at=now_iso,
            )

        if ProviderStatus.AUTH_FAILURE in statuses:
            return ProviderResponse(
                provider_name=self.provider_name,
                status=ProviderStatus.AUTH_FAILURE,
                error_message=error_detail,
                records=[],
                retrieved_at=now_iso,
            )

        return ProviderResponse(
            provider_name=self.provider_name,
            status=ProviderStatus.NO_DATA,
            error_message=f"No usable fallback marine/weather data available for ({lat_val}, {lon_val}).",
            records=[],
            raw_response=raw_payload or None,
            retrieved_at=now_iso,
        )

    def _parse_fallback_payload(
        self,
        marine_json: Dict[str, Any],
        weather_json: Dict[str, Any],
        latitude: float,
        longitude: float,
        retrieved_at: str,
    ) -> List[NormalizedMarineRecord]:
        records: List[NormalizedMarineRecord] = []
        marine_curr = marine_json.get("current", {}) if isinstance(marine_json, dict) else {}
        weather_curr = weather_json.get("current", {}) if isinstance(weather_json, dict) else {}
        if not isinstance(marine_curr, dict):
            marine_curr = {}
        if not isinstance(weather_curr, dict):
            weather_curr = {}

        marine_valid_time = _normalize_utc_iso(marine_curr.get("time"), fallback_iso=retrieved_at)
        weather_valid_time = _normalize_utc_iso(weather_curr.get("time"), fallback_iso=retrieved_at)

        # Ocean Physics mappings
        ocean_mappings = {
            "wave_height": ("wave_height", "m"),
            "wave_direction": ("wave_direction", "deg"),
            "wave_period": ("wave_period", "s"),
            "swell_wave_height": ("swell_wave_height", "m"),
            "swell_wave_direction": ("swell_wave_direction", "deg"),
            "swell_wave_period": ("swell_wave_period", "s"),
            "wind_wave_height": ("wind_wave_height", "m"),
            "wind_wave_direction": ("wind_wave_direction", "deg"),
            "wind_wave_period": ("wind_wave_period", "s"),
            "ocean_current_velocity": ("ocean_current_velocity", "km/h"),
            "ocean_current_direction": ("ocean_current_direction", "deg"),
            "sea_surface_temperature": ("sea_surface_temperature", "C"),
        }

        for field, (param_name, unit) in ocean_mappings.items():
            num_val = _safe_float(marine_curr.get(field))
            if num_val is not None:
                records.append(
                    NormalizedMarineRecord(
                        parameter=param_name,
                        value=num_val,
                        unit=unit,
                        latitude=latitude,
                        longitude=longitude,
                        valid_time=marine_valid_time,
                        retrieved_at=retrieved_at,
                        source=self.provider_name,
                        data_type=MarineDataType.MODEL,
                        freshness_status=DataFreshnessStatus.FRESH,
                        quality_status=DataQualityStatus.VALIDATED,
                        confidence=0.85,
                        raw_identifier="OPEN_METEO_MARINE_V1",
                    )
                )

        # Atmospheric mappings
        atmo_mappings = {
            "wind_speed_10m": ("wind_speed", "km/h"),
            "wind_direction_10m": ("wind_direction", "deg"),
            "temperature_2m": ("temperature", "C"),
            "relative_humidity_2m": ("relative_humidity", "%"),
            "precipitation": ("precipitation", "mm"),
            "surface_pressure": ("pressure", "hPa"),
        }

        for field, (param_name, unit) in atmo_mappings.items():
            num_val = _safe_float(weather_curr.get(field))
            if num_val is not None:
                records.append(
                    NormalizedMarineRecord(
                        parameter=param_name,
                        value=num_val,
                        unit=unit,
                        latitude=latitude,
                        longitude=longitude,
                        valid_time=weather_valid_time,
                        retrieved_at=retrieved_at,
                        source=self.provider_name,
                        data_type=MarineDataType.MODEL,
                        freshness_status=DataFreshnessStatus.FRESH,
                        quality_status=DataQualityStatus.VALIDATED,
                        confidence=0.85,
                        raw_identifier="OPEN_METEO_FORECAST_V1",
                    )
                )

        return records
