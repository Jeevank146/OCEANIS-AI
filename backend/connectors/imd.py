import os
import re
import logging
import threading
import time

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from urllib.parse import urljoin

import requests
from dotenv import load_dotenv
from sqlalchemy.orm import Session

from connectors.base import BaseMarineDataProvider
from models.weather import WeatherObservation

from schemas.marine_provider import (
    DataFreshnessStatus,
    DataQualityStatus,
    MarineDataType,
    NormalizedMarineRecord,
    ProviderResponse,
    ProviderStatus,
    RegionalMarineBulletin,
)


logger = logging.getLogger(__name__)

# ---------------------------------------------------------
# ENVIRONMENT
# ---------------------------------------------------------

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

load_dotenv(
    os.path.join(BACKEND_DIR, ".env"),
    override=False,
)


class IMDProvider(BaseMarineDataProvider):
    """
    India Meteorological Department API connector.

    Authentication:
        - Permanent API key: X-API-KEY
        - JWT access token: Authorization: Bearer <token>

    JWT:
        - Generated using registered IMD email/password.
        - Cached in memory.
        - Refreshed before expiry.
        - Refreshed once after HTTP 401.

    Important:
        API endpoint paths are kept separate from URL construction.
        Both absolute URLs and relative paths are supported.
    """

    TOKEN_ENDPOINT = (
        "https://api.imd.gov.in/api/oauth/token.php"
    )

    BULLETIN_ENDPOINT = (
        "https://api.imd.gov.in/api/v1/seabulletin"
    )

    def __init__(
        self,
        api_key: Optional[str] = None,
        jwt_token: Optional[str] = None,
        base_url: Optional[str] = None,
        timeout: float = 15.0,
    ):
        self.api_key = (
            api_key
            if api_key is not None
            else os.getenv("IMD_API_KEY", "")
        ).strip()

        self.email = os.getenv("IMD_EMAIL", "").strip()
        self.password = os.getenv("IMD_PASSWORD", "").strip()

        self.base_url = (
            base_url
            or os.getenv(
                "IMD_BASE_URL",
                "https://api.imd.gov.in/api",
            )
        ).rstrip("/") + "/"

        self.timeout = timeout

        # An explicitly supplied JWT is supported for compatibility.
        self._access_token = (jwt_token or "").strip()
        self._explicit_jwt_supplied = bool(self._access_token)

        # Unknown externally supplied token expiry:
        # use a conservative five-minute cache.
        self._token_expires_at = (
            time.monotonic() + 300
            if self._access_token
            else 0
        )

        self._token_lock = threading.Lock()
        self._session = requests.Session()

    # ---------------------------------------------------------
    # URL HANDLING
    # ---------------------------------------------------------

    def _build_url(self, endpoint: str) -> str:
        """
        Build a URL without duplicating IMD_BASE_URL.

        Absolute endpoint:
            Returned unchanged.

        Relative endpoint:
            Joined with IMD_BASE_URL.
        """

        if endpoint.startswith(("http://", "https://")):
            return endpoint

        return urljoin(self.base_url, endpoint.lstrip("/"))

    # ---------------------------------------------------------
    # PROVIDER INFORMATION
    # ---------------------------------------------------------

    @property
    def provider_name(self) -> str:
        return "IMD"

    @property
    def provider_category(self) -> str:
        return "WEATHER_RADAR_AND_ATMOSPHERE"

    @property
    def governing_authority(self) -> str:
        return "India Meteorological Department (IMD) / MoES"

    @property
    def is_configured(self) -> bool:
        """
        Automatic JWT generation requires:
            IMD_API_KEY
            IMD_EMAIL
            IMD_PASSWORD
        """
        return bool(
            self.api_key
            and (
                self._explicit_jwt_supplied
                or (self.email and self.password)
            )
        )

    # ---------------------------------------------------------
    # JWT AUTHENTICATION
    # ---------------------------------------------------------

    def _generate_jwt(self) -> str:
        """
        Generate a JWT using registered IMD account credentials.

        Token endpoint:
            POST https://api.imd.gov.in/api/oauth/token.php

        Expected JSON response:
            {
                "access_token": "...",
                "expires_in": 3600
            }

        The exact request/response format must match the
        authentication documentation provided by IMD.
        """

        if not self.email or not self.password:
            raise RuntimeError(
                "IMD_EMAIL or IMD_PASSWORD is missing."
            )

        if not self.api_key:
            raise RuntimeError("IMD_API_KEY is missing.")

        url = self._build_url(self.TOKEN_ENDPOINT)

        payload = {
            "email": self.email,
            "password": self.password,
        }

        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-API-KEY": self.api_key,
            "User-Agent": "OCEANIS-Intelligence-Platform/1.0",
        }

        try:
            response = self._session.post(
                url,
                json=payload,
                headers=headers,
                timeout=self.timeout,
            )

            response.raise_for_status()

            data = response.json()

            if not isinstance(data, dict):
                raise RuntimeError(
                    "IMD token response is not a JSON object."
                )

            access_token = (
                data.get("access_token")
                or data.get("accessToken")
                or data.get("token")
            )

            if not isinstance(access_token, str) or not access_token.strip():
                raise RuntimeError(
                    "IMD token response did not contain a recognized "
                    "access token field."
                )

            expires_in = int(data.get("expires_in", 3600))

            if expires_in <= 0:
                raise RuntimeError(
                    "IMD returned an invalid token expiry."
                )

            self._access_token = access_token.strip()

            # Refresh before expiry.
            refresh_margin = min(
                60,
                max(5, expires_in * 0.10),
            )

            effective_lifetime = max(
                1,
                expires_in - refresh_margin,
            )

            self._token_expires_at = (
                time.monotonic() + effective_lifetime
            )

            logger.info(
                "IMD JWT generated successfully. "
                "Reported lifetime: %s seconds.",
                expires_in,
            )

            return self._access_token

        except requests.RequestException as exc:
            logger.error(
                "IMD JWT HTTP request failed: %s",
                type(exc).__name__,
            )

            raise RuntimeError(
                "IMD JWT generation failed. Check the token endpoint, "
                "API key and account credentials."
            ) from exc

        except (ValueError, TypeError) as exc:
            logger.error(
                "IMD returned an invalid token response."
            )

            raise RuntimeError(
                "Unable to parse IMD JWT response."
            ) from exc

    def _get_access_token(
        self,
        force_refresh: bool = False,
    ) -> str:
        """
        Return a cached JWT or generate a fresh one.

        Thread-safe token generation.
        """

        with self._token_lock:

            token_is_valid = (
                bool(self._access_token)
                and time.monotonic() < self._token_expires_at
            )

            if token_is_valid and not force_refresh:
                return self._access_token

            return self._generate_jwt()

    # ---------------------------------------------------------
    # AUTHENTICATION HEADERS
    # ---------------------------------------------------------

    def get_auth_headers(
        self,
        force_refresh: bool = False,
    ) -> Dict[str, str]:

        if not self.api_key:
            raise RuntimeError("IMD_API_KEY is missing.")

        token = self._get_access_token(
            force_refresh=force_refresh
        )

        return {
            "Accept": "application/json",
            "User-Agent": "OCEANIS-Intelligence-Platform/1.0",
            "X-API-KEY": self.api_key,
            "Authorization": f"Bearer {token}",
        }

    # ---------------------------------------------------------
    # AUTHENTICATED GET REQUEST
    # ---------------------------------------------------------

    def _get_with_auth(
        self,
        endpoint: str,
        params: Optional[Dict[str, Any]] = None,
    ) -> requests.Response:
        """
        Send an authenticated GET request.

        HTTP 401:
            Refresh JWT and retry once.

        Other responses:
            Return immediately.
        """

        url = self._build_url(endpoint)

        response: Optional[requests.Response] = None

        for attempt in range(2):
            try:
                headers = self.get_auth_headers(
                    force_refresh=(attempt == 1)
                )
            except RuntimeError:
                # A supplied JWT may be usable without account credentials.
                # If it is rejected and no refresh credentials exist, return
                # the original 401 instead of attempting a second refresh.
                if response is not None:
                    return response
                raise

            try:
                response = self._session.get(
                    url,
                    headers=headers,
                    params=params,
                    timeout=self.timeout,
                )
            except requests.RequestException:
                raise

            if response.status_code != 401:
                return response

            if attempt == 0:
                logger.warning(
                    "IMD returned HTTP 401. "
                    "Refreshing JWT and retrying once."
                )

        if response is None:
            raise RuntimeError(
                "IMD request did not produce an HTTP response."
            )

        return response

    # ---------------------------------------------------------
    # LEGACY CONNECTOR METHODS
    # ---------------------------------------------------------

    def fetch(self, **kwargs: Any) -> Dict[str, Any]:

        latitude = kwargs.get("latitude", 0.0)
        longitude = kwargs.get("longitude", 0.0)

        result = self.fetch_marine_data(
            latitude=latitude,
            longitude=longitude,
        )

        if result.status not in (
            ProviderStatus.HEALTHY,
            ProviderStatus.NO_DATA,
        ):
            raise requests.RequestException(
                result.error_message or "IMD request failed."
            )

        return result.raw_response or {}

    def normalize(self, raw_data: Any) -> Dict[str, Any]:

        weather_data = raw_data

        if isinstance(raw_data, dict):
            weather_data = raw_data.get("weather", raw_data)

        elif isinstance(raw_data, list) and raw_data:
            weather_data = raw_data

        return {
            "source": self.provider_name,
            "retrieved_at": datetime.now(timezone.utc).isoformat(),
            "data_type": "OFFICIAL_WARNING",
            "quality_flag": "OFFICIAL_VALIDATED",
            "weather": weather_data,
        }

    # ---------------------------------------------------------
    # FETCH IMD SEA AREA BULLETIN
    # ---------------------------------------------------------

    def fetch_marine_data(
        self,
        latitude: float,
        longitude: float,
        variables: Optional[List[str]] = None,
        start_time: Optional[datetime] = None,
        end_time: Optional[datetime] = None,
        location_context: Optional[Dict[str, Any]] = None,
    ) -> ProviderResponse:

        now = datetime.now(timezone.utc)
        now_iso = now.isoformat()

        if not self.is_configured:
            return ProviderResponse(
                provider_name=self.provider_name,
                status=ProviderStatus.CONFIGURATION_REQUIRED,
                error_message=(
                    "IMD requires IMD_API_KEY, IMD_EMAIL and "
                    "IMD_PASSWORD in backend/.env."
                ),
                records=[],
                raw_response=None,
                retrieved_at=now_iso,
            )

        try:
            response = self._get_with_auth(
                endpoint=self.BULLETIN_ENDPOINT,
            )

            response_text = response.text.lower()

            # -------------------------------------------------
            # HTTP 401
            # -------------------------------------------------

            if response.status_code == 401:
                return ProviderResponse(
                    provider_name=self.provider_name,
                    status=ProviderStatus.AUTH_FAILURE,
                    error_message=(
                        "IMD authentication failed after JWT refresh. "
                        "Verify API key, account credentials and token "
                        "generation endpoint."
                    ),
                    records=[],
                    raw_response=None,
                    retrieved_at=now_iso,
                )

            # -------------------------------------------------
            # HTTP 403
            # -------------------------------------------------

            if response.status_code == 403:

                if (
                    "ip" in response_text
                    and (
                        "whitelist" in response_text
                        or "allow" in response_text
                        or "denied" in response_text
                    )
                ):
                    error_message = (
                        "IMD server IP whitelist restriction: "
                        "Check the IP registered for this API key."
                    )
                else:
                    error_message = (
                        "IMD returned HTTP 403. Check API key permissions, "
                        "account authorization and endpoint access."
                    )

                return ProviderResponse(
                    provider_name=self.provider_name,
                    status=ProviderStatus.AUTH_FAILURE,
                    error_message=error_message,
                    records=[],
                    raw_response=None,
                    retrieved_at=now_iso,
                )

            # -------------------------------------------------
            # HTTP 404
            # -------------------------------------------------

            if response.status_code == 404:
                logger.error(
                    "IMD endpoint not found: %s",
                    response.url,
                )

                return ProviderResponse(
                    provider_name=self.provider_name,
                    status=ProviderStatus.UNAVAILABLE,
                    error_message=(
                        "IMD returned HTTP 404. The configured bulletin "
                        "endpoint was not found. Verify the exact path "
                        "in the official IMD API documentation."
                    ),
                    records=[],
                    raw_response=None,
                    retrieved_at=now_iso,
                )

            # -------------------------------------------------
            # HTTP 204
            # -------------------------------------------------

            if response.status_code == 204:
                return ProviderResponse(
                    provider_name=self.provider_name,
                    status=ProviderStatus.NO_DATA,
                    error_message="IMD returned HTTP 204: No content.",
                    records=[],
                    raw_response=None,
                    retrieved_at=now_iso,
                )

            response.raise_for_status()

            # -------------------------------------------------
            # PARSE JSON
            # -------------------------------------------------

            try:
                payload = response.json()

            except ValueError:
                return ProviderResponse(
                    provider_name=self.provider_name,
                    status=ProviderStatus.INVALID_RESPONSE,
                    error_message=(
                        "IMD returned a response that is not valid JSON."
                    ),
                    records=[],
                    raw_response=None,
                    retrieved_at=now_iso,
                )

            regional_bulletins = self._parse_regional_bulletins(
                payload=payload,
                retrieved_at=now_iso,
            )

            records: List[NormalizedMarineRecord] = []
            if not regional_bulletins:
                records = self._parse_imd_payload(
                    payload=payload,
                    latitude=latitude,
                    longitude=longitude,
                    retrieved_at=now_iso,
                )

            empty_wrapper_payload = False
            if isinstance(payload, dict):
                for key, value in payload.items():
                    normalized_key = re.sub(r"[^a-z0-9]", "", key.lower())
                    if normalized_key in {
                        "data",
                        "bulletin",
                        "bulletins",
                        "regionalbulletins",
                        "regionalbulletin",
                        "seaareabulletins",
                        "seaareabulletin",
                        "results",
                        "items",
                        "forecast",
                        "forecasts",
                    }:
                        if value in (None, [], {}):
                            empty_wrapper_payload = True
                        break

            raw_response = payload if isinstance(payload, dict) else {"data": payload}

            if regional_bulletins:
                logger.info(
                    "IMD regional bulletins retrieved successfully. Bulletins: %s",
                    len(regional_bulletins),
                )
                return ProviderResponse(
                    provider_name=self.provider_name,
                    status=ProviderStatus.HEALTHY,
                    error_message=None,
                    records=[],
                    regional_bulletins=regional_bulletins,
                    raw_response=raw_response,
                    retrieved_at=now_iso,
                )

            if records:
                logger.info(
                    "IMD point observations retrieved successfully. Records: %s",
                    len(records),
                )
                return ProviderResponse(
                    provider_name=self.provider_name,
                    status=ProviderStatus.HEALTHY,
                    error_message=None,
                    records=records,
                    regional_bulletins=[],
                    raw_response=raw_response,
                    retrieved_at=now_iso,
                )

            if (
                payload is None
                or payload == {}
                or payload == []
                or empty_wrapper_payload
            ):
                return ProviderResponse(
                    provider_name=self.provider_name,
                    status=ProviderStatus.NO_DATA,
                    error_message="IMD returned an empty bulletin/observation payload.",
                    records=[],
                    regional_bulletins=[],
                    raw_response=raw_response,
                    retrieved_at=now_iso,
                )

            return ProviderResponse(
                provider_name=self.provider_name,
                status=ProviderStatus.INVALID_RESPONSE,
                error_message="IMD response contained no recognizable regional bulletin or point-observation fields.",
                records=[],
                regional_bulletins=[],
                raw_response=raw_response,
                retrieved_at=now_iso,
            )

        except requests.Timeout:

            logger.warning("IMD request timed out.")

            return ProviderResponse(
                provider_name=self.provider_name,
                status=ProviderStatus.TIMEOUT,
                error_message="IMD upstream server timed out.",
                records=[],
                raw_response=None,
                retrieved_at=now_iso,
            )

        except requests.HTTPError as exc:

            status_code = (
                exc.response.status_code
                if exc.response is not None
                else None
            )

            logger.warning(
                "IMD HTTP error. Status: %s",
                status_code,
            )

            return ProviderResponse(
                provider_name=self.provider_name,
                status=ProviderStatus.UNAVAILABLE,
                error_message=(
                    f"IMD returned HTTP error: {status_code}"
                ),
                records=[],
                raw_response=None,
                retrieved_at=now_iso,
            )

        except requests.RequestException as exc:

            logger.warning(
                "IMD network request failed: %s",
                type(exc).__name__,
            )

            return ProviderResponse(
                provider_name=self.provider_name,
                status=ProviderStatus.UNAVAILABLE,
                error_message=(
                    f"IMD network request failed: {type(exc).__name__}"
                ),
                records=[],
                raw_response=None,
                retrieved_at=now_iso,
            )

        except Exception as exc:

            logger.error(
                "IMD connector error: %s",
                type(exc).__name__,
                exc_info=True,
            )

            return ProviderResponse(
                provider_name=self.provider_name,
                status=ProviderStatus.INVALID_RESPONSE,
                error_message=(
                    f"IMD connector error: {type(exc).__name__}"
                ),
                records=[],
                raw_response=None,
                retrieved_at=now_iso,
            )

    # ---------------------------------------------------------
    # PARSE IMD RESPONSE
    # ---------------------------------------------------------

    @staticmethod
    def _normalized_field_name(value: Any) -> str:
        if not isinstance(value, str):
            return ""
        return re.sub(r"[^a-z0-9]", "", value.lower())

    @classmethod
    def _get_source_value(cls, item: Dict[str, Any], candidates: List[str]) -> Any:
        candidate_names = {cls._normalized_field_name(candidate) for candidate in candidates}
        for key, value in item.items():
            if cls._normalized_field_name(key) in candidate_names:
                return value
        return None

    def _parse_regional_bulletins(
        self,
        payload: Any,
        retrieved_at: str,
    ) -> List[RegionalMarineBulletin]:
        """Parse IMD regional sea-area bulletin payloads without creating point records."""
        if isinstance(payload, list):
            items = payload
        elif isinstance(payload, dict):
            items: List[Any] = []
            wrapper_names = {
                "data",
                "bulletin",
                "bulletins",
                "regionalbulletins",
                "regionalbulletin",
                "seaareabulletins",
                "seaareabulletin",
                "results",
                "items",
                "forecast",
                "forecasts",
            }
            for key, value in payload.items():
                if self._normalized_field_name(key) in wrapper_names:
                    if isinstance(value, list):
                        items.extend(value)
                    elif isinstance(value, dict):
                        items.append(value)

            if not items:
                if payload and any(isinstance(value, dict) for value in payload.values()):
                    for key, value in payload.items():
                        if isinstance(value, dict):
                            nested_keys = {
                                self._normalized_field_name(nested_key)
                                for nested_key in value.keys()
                            }
                            regional_marker_names = {
                                "region",
                                "regionname",
                                "seaname",
                                "seaareaname",
                                "area",
                                "areaofresponsibility",
                                "wind",
                                "winds",
                                "validfrom",
                                "validity",
                                "tttwarning",
                                "synopticsituation",
                                "weathersituation",
                                "weatherconditions",
                                "seacondition",
                                "seastate",
                            }
                            if not (nested_keys & regional_marker_names):
                                continue
                            item_copy = dict(value)
                            if "region" not in self._source_keys(item_copy):
                                item_copy["Region"] = key
                            items.append(item_copy)
                elif payload:
                    items = [payload]
        else:
            return []

        bulletins: List[RegionalMarineBulletin] = []
        regional_markers = {
            "region",
            "regionname",
            "seaname",
            "seaareaname",
            "area",
            "areaofresponsibility",
            "wind",
            "winds",
            "validfrom",
            "validity",
            "tttwarning",
            "synopticsituation",
            "weathersituation",
            "weatherconditions",
            "seacondition",
            "seastate",
        }
        point_markers = {
            "stationid",
            "station",
            "latitude",
            "longitude",
            "lat",
            "lon",
            "dateofobservation",
            "observationtime",
            "timestamp",
        }

        for item in items:
            if not isinstance(item, dict):
                continue

            normalized_keys = {self._normalized_field_name(key) for key in item.keys()}
            if normalized_keys & point_markers:
                continue
            if not (normalized_keys & regional_markers):
                continue

            region = self._get_source_value(
                item,
                ["Region", "Region Name", "Sea Area", "Sea Area Name", "Area", "Marine Region"],
            )
            region_id = self._get_source_value(
                item,
                ["Region Id", "Region ID", "Region_Id", "Id", "ID", "Bulletin Id", "Raw Identifier"],
            )
            wind_text = self._get_source_value(
                item,
                ["Wind", "Wind Information", "Wind Forecast", "Winds", "Surface Wind"],
            )

            original_wind_text = wind_text.strip() if isinstance(wind_text, str) else None
            wind_direction = None
            wind_min = None
            wind_max = None
            gust = None

            if isinstance(wind_text, str) and wind_text.strip():
                text = wind_text.strip()

                gust_match = re.search(
                    r"gust(?:ing)?(?:\s+up\s+to)?\s*(\d+(?:\.\d+)?)",
                    text,
                    flags=re.IGNORECASE,
                )
                if gust_match:
                    gust = float(gust_match.group(1))

                range_match = re.search(
                    r"(\d+(?:\.\d+)?)\s*(?:-|–|—|to)\s*(\d+(?:\.\d+)?)",
                    text,
                    flags=re.IGNORECASE,
                )
                if range_match:
                    wind_min = float(range_match.group(1))
                    wind_max = float(range_match.group(2))
                else:
                    single_match = re.search(
                        r"(?<!gusting\s)(\d+(?:\.\d+)?)\s*(?:kts?|knots?)",
                        text,
                        flags=re.IGNORECASE,
                    )
                    if single_match:
                        wind_min = float(single_match.group(1))
                        wind_max = float(single_match.group(1))

                if "," in text:
                    direction_text = text.split(",", 1)[0].strip()
                else:
                    number_match = re.search(r"\d", text)
                    direction_text = text[:number_match.start()].strip() if number_match else None

                if direction_text:
                    direction_text = re.sub(
                        r"^mainly\s+",
                        "",
                        direction_text,
                        flags=re.IGNORECASE,
                    ).strip(" ,;-")
                    if direction_text:
                        wind_direction = direction_text

            weather = self._get_source_value(
                item,
                ["Weather", "Weather Situation", "Weather Conditions", "Forecast Weather"],
            )
            visibility = self._get_source_value(
                item,
                ["Visibility", "Vis", "Visibility Information"],
            )
            sea_condition = self._get_source_value(
                item,
                ["Sea Condition", "Sea State", "Sea Conditions", "State of Sea"],
            )
            ttt_warning = self._get_source_value(
                item,
                ["TTT Warning", "TTT", "Warning", "Warnings", "TTT/Warning"],
            )
            synoptic_situation = self._get_source_value(
                item,
                ["Synoptic Situation", "Synoptic", "Synoptic Analysis", "Situation"],
            )
            valid_from = self._get_source_value(
                item,
                ["Valid From", "Valid_From", "ValidFrom", "From", "Issued At"],
            )
            validity = self._get_source_value(
                item,
                ["Validity", "Valid Till", "Valid To", "Valid Period", "Validity Period"],
            )
            raw_identifier = self._get_source_value(
                item,
                ["Raw Identifier", "Raw Id", "Id", "ID", "Region Id", "Region ID", "Bulletin Id"],
            )

            bulletins.append(
                RegionalMarineBulletin(
                    region=str(region).strip() if region not in (None, "") else None,
                    region_id=str(region_id).strip() if region_id not in (None, "") else None,
                    wind_direction=wind_direction,
                    wind_speed_min_knots=wind_min,
                    wind_speed_max_knots=wind_max,
                    gust_speed_knots=gust,
                    original_wind_text=original_wind_text,
                    weather=weather,
                    visibility=visibility,
                    sea_condition=sea_condition,
                    ttt_warning=ttt_warning,
                    synoptic_situation=synoptic_situation,
                    valid_from=valid_from,
                    validity=validity,
                    source=self.provider_name,
                    retrieved_at=retrieved_at,
                    raw_identifier=str(raw_identifier).strip() if raw_identifier not in (None, "") else None,
                    raw_data=item,
                )
            )

        return bulletins

    @classmethod
    def _source_keys(cls, item: Dict[str, Any]) -> set:
        return {
            cls._normalized_field_name(key)
            for key in item.keys()
        }

    def _parse_imd_payload(
        self,
        payload: Any,
        latitude: float,
        longitude: float,
        retrieved_at: str,
    ) -> List[NormalizedMarineRecord]:

        records: List[NormalizedMarineRecord] = []

        if isinstance(payload, list):
            items = payload

        elif isinstance(payload, dict):

            possible_items = payload.get("data", payload)

            if isinstance(possible_items, list):
                items = possible_items
            else:
                items = [possible_items]

        else:
            return records

        mappings = {
            "wind_speed": ("wind_speed", "km/h"),
            "Wind Speed KMPH": ("wind_speed", "km/h"),
            "wind_gust": ("wind_gust", "km/h"),
            "wind_direction": ("wind_direction", "deg"),
            "Wind Direction": ("wind_direction", "deg"),
            "temperature": ("temperature", "C"),
            "Temperature": ("temperature", "C"),
            "air_temperature": ("temperature", "C"),
            "humidity": ("humidity", "%"),
            "Humidity": ("humidity", "%"),
            "relative_humidity": ("humidity", "%"),
            "pressure": ("pressure", "hPa"),
            "Mean Sea Level Pressure": ("pressure", "hPa"),
            "surface_pressure": ("pressure", "hPa"),
            "rainfall": ("precipitation", "mm"),
            "Last 24 hrs Rainfall": ("precipitation", "mm"),
            "precipitation": ("precipitation", "mm"),
            "visibility": ("visibility", "km"),
        }

        for item in items:

            if not isinstance(item, dict):
                continue

            valid_time = (
                item.get("Valid From")
                or item.get("Date of Observation")
                or item.get("valid_time")
                or item.get("timestamp")
                or retrieved_at
            )

            raw_id = (
                item.get("Id")
                or item.get("Station Id")
                or item.get("Station")
            )

            # Numeric weather observations.
            for field, (parameter, unit) in mappings.items():

                if field not in item or item[field] is None:
                    continue

                try:
                    value = float(item[field])

                    records.append(
                        NormalizedMarineRecord(
                            parameter=parameter,
                            value=value,
                            text_value=None,
                            unit=unit,
                            latitude=latitude,
                            longitude=longitude,
                            valid_time=valid_time,
                            retrieved_at=retrieved_at,
                            source=self.provider_name,
                            data_type=MarineDataType.OBSERVED,
                            freshness_status=DataFreshnessStatus.FRESH,
                            quality_status=DataQualityStatus.VALIDATED,
                            confidence=0.90,
                            raw_identifier=raw_id,
                        )
                    )

                except (ValueError, TypeError):
                    continue

            # Textual wind observations, e.g. "15 - 20 kts".
            wind_text = item.get("Wind")

            if isinstance(wind_text, str):

                match = re.search(
                    r"(\d+(?:\.\d+)?)\s*"
                    r"(?:-\s*(\d+(?:\.\d+)?))?\s*kts?",
                    wind_text,
                    flags=re.IGNORECASE,
                )

                if match:

                    first = float(match.group(1))

                    second = (
                        float(match.group(2))
                        if match.group(2)
                        else first
                    )

                    average_knots = (first + second) / 2
                    speed_kmh = average_knots * 1.852

                    records.append(
                        NormalizedMarineRecord(
                            parameter="wind_speed",
                            value=round(speed_kmh, 2),
                            text_value=None,
                            unit="km/h",
                            latitude=latitude,
                            longitude=longitude,
                            valid_time=valid_time,
                            retrieved_at=retrieved_at,
                            source=self.provider_name,
                            data_type=MarineDataType.OBSERVED,
                            freshness_status=DataFreshnessStatus.FRESH,
                            quality_status=DataQualityStatus.VALIDATED,
                            confidence=0.85,
                            raw_identifier=raw_id,
                        )
                    )

        return records

    # ---------------------------------------------------------
    # DATABASE PERSISTENCE
    # ---------------------------------------------------------

    def persist_weather_observation(
        self,
        db: Session,
        records: List[NormalizedMarineRecord],
        latitude: float,
        longitude: float,
        observed_at: Optional[datetime] = None,
    ) -> Optional[WeatherObservation]:

        if not records:
            return None

        observed_time = (
            observed_at or datetime.now(timezone.utc)
        )

        metrics: Dict[str, float] = {}

        for record in records:

            if record.value is not None:
                metrics[record.parameter] = record.value

        observation = WeatherObservation(
            latitude=latitude,
            longitude=longitude,
            observed_at=observed_time,
            temperature_c=metrics.get("temperature"),
            humidity_percent=metrics.get("humidity"),
            wind_speed_kmh=metrics.get("wind_speed"),
            wind_direction_deg=metrics.get("wind_direction"),
            precipitation_mm=metrics.get("precipitation"),
            source=self.provider_name,
            source_timezone="Asia/Kolkata",
        )

        try:
            db.add(observation)
            db.commit()
            db.refresh(observation)

            return observation

        except Exception:
            db.rollback()

            logger.exception(
                "Failed to persist IMD weather observation."
            )

            raise
